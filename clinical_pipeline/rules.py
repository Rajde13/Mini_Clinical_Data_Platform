"""Every data rule in one place: file layouts, rule explanations, lab units.

Nothing here refers to a particular patient or to an expected answer.
"""

REQUIRED_COLUMNS = {
    "patients": [
        "Id", "BIRTHDATE", "DEATHDATE", "SSN", "DRIVERS", "PASSPORT", "PREFIX", "FIRST",
        "LAST", "SUFFIX", "MAIDEN", "MARITAL", "RACE", "ETHNICITY", "GENDER", "BIRTHPLACE",
        "ADDRESS", "CITY", "STATE", "COUNTY", "ZIP", "LAT", "LON",
    ],
    "conditions": ["START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"],
    "medications": [
        "START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION", "REASONCODE",
    ],
    "observations": [
        "DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE",
    ],
}

# rule -> (action, explanation)
#   rejected: the row cannot be trusted, so it is left out and logged
#   removed:  the row is redundant or unsafe to publish, so it is left out and logged
#   changed:  the row is kept with a corrected value
#   flagged:  the row is kept as it was and marked or counted
RULES = {
    "malformed_row": ("rejected", "Wrong number of columns, or bytes that are not valid text"),
    "exact_duplicate": ("removed", "Every column matches an earlier row; the first copy is kept"),
    "missing_patient_id": ("rejected", "No patient ID, so the row belongs to nobody"),
    "conflicting_patient_id": ("rejected", "Two different patient rows share one ID, so neither can be trusted"),
    "invalid_birth_date": ("rejected", "Birth date is blank, impossible or in the future"),
    "invalid_death_date": ("changed", "Death date is impossible or before birth; set to blank"),
    "unknown_patient": ("rejected", "The patient ID is not in patients.csv"),
    "patient_rejected": ("rejected", "The patient's own row in patients.csv was rejected"),
    "invalid_date": ("rejected", "Event date is blank, impossible or in the future"),
    "before_birth": ("rejected", "Event is dated before the patient was born"),
    "after_death": ("flagged", "Event is dated after death; kept, because causes of death are recorded later"),
    "invalid_stop_date": ("changed", "Stop date is impossible; set to blank"),
    "stop_before_start": ("changed", "Stop date is before the start date; start kept, stop set to blank"),
    "open_ended": ("flagged", "Blank stop date; kept, and read as still ongoing"),
    "missing_code": ("rejected", "No diagnosis, drug or test code"),
    "missing_drug_name": ("rejected", "No drug name, so no generic name can be worked out"),
    "drug_name_changed": ("changed", "Drug name reduced to its generic ingredients"),
    "drug_name_unrecognised": ("flagged", "No strength or known brand in the drug name; lower-cased text used"),
    "blank_value": ("rejected", "Test has no result"),
    "non_numeric_value": ("rejected", "Numeric test whose result is not a number"),
    "missing_unit": ("rejected", "Numeric result with no unit, for a test that has one"),
    "unsupported_unit": ("rejected", "Unit cannot be converted to the unit used for this test"),
    "implausible_value": ("rejected", "Value is outside what is physically possible for this test and unit"),
    "unit_converted": ("changed", "Value converted to the unit used for this test"),
    "unit_mislabelled": ("changed", "The value only makes sense in another unit; unit or value corrected"),
    "unit_spelling": ("changed", "Same unit written differently; one spelling used"),
    "extreme_value": ("flagged", "Creatinine above 20 mg/dL; kept and marked suspect"),
    "unscannable_value": ("removed", "Waveform or image stored as text; it cannot be checked for identifiers"),
    "identifier_in_text": ("removed", "A code, unit or result contains something that identifies a patient"),
    "description_withheld": ("changed", "A description contains something that identifies a patient; set to blank"),
}

# Different spellings of the same unit.
UNIT_ALIASES = {
    "[iU]/L": "U/L", "IU/L": "U/L", "K/uL": "10*3/uL", "ng/dl": "ng/dL", "mg/dl": "mg/dL",
    "g/dl": "g/dL", "null": None, "percent": "%",
}

MAX_TEXT_LENGTH = 200


def _band(code, unit, low, high, canonical, factor=1.0, offset=0.0, rule=None):
    return (code, unit, float(low), float(high), canonical, factor, offset, rule)


def _simple(codes, unit, low, high, *conversions):
    """One accepted unit, plus (unit, low, high, factor) conversions into it."""
    rows = []
    for code in codes:
        rows.append(_band(code, unit, low, high, unit))
        for other, lo, hi, factor in conversions:
            rows.append(_band(code, other, lo, hi, unit, factor, 0.0, "unit_converted"))
    return rows


# Tests with a fixed unit. A row must match a unit AND its range: a wrong unit is
# rejected as unsupported_unit and an impossible value as implausible_value.
# Tests not listed keep their most common unit; rows in any other unit are rejected.
UNIT_BANDS = [
    # HbA1c. IFCC mmol/mol to NGSP %: % = 0.09148 * x + 2.152
    _band("4548-4", "%", 2, 20, "%"),
    _band("4548-4", "mmol/mol", 5, 195, "%", 0.09148, 2.152, "unit_converted"),
    # Total protein: 60-80 cannot be g/dL (a normal result is 6-8), so it is g/L.
    _band("2885-2", "g/dL", 2, 15, "g/dL"),
    _band("2885-2", "g/dL", 20, 150, "g/dL", 0.1, 0.0, "unit_mislabelled"),
    _band("2885-2", "g/L", 20, 150, "g/dL", 0.1, 0.0, "unit_converted"),
    # Globulin: 2-3.5 cannot be g/L (a normal result is 20-35), so it is g/dL.
    _band("10834-0", "g/dL", 0.5, 10, "g/dL"),
    _band("10834-0", "g/L", 0.5, 9.999, "g/dL", 1.0, 0.0, "unit_mislabelled"),
    _band("10834-0", "g/L", 10, 100, "g/dL", 0.1, 0.0, "unit_converted"),
    # eGFR: the test code itself means "per 1.73 m2".
    _band("33914-3", "mL/min/{1.73_m2}", 0, 300, "mL/min/{1.73_m2}"),
    _band("33914-3", "mL/min", 0, 300, "mL/min/{1.73_m2}", 1.0, 0.0, "unit_spelling"),
    *_simple(["2339-0", "2345-7"], "mg/dL", 5, 3000, ("mmol/L", 0.3, 170, 18.016)),
    *_simple(["2093-3", "18262-6", "2085-9"], "mg/dL", 0, 2000, ("mmol/L", 0, 50, 38.67)),
    *_simple(["2571-8"], "mg/dL", 0, 20000, ("mmol/L", 0, 220, 88.57)),
    *_simple(["2160-0", "38483-4"], "mg/dL", 0, 150, ("umol/L", 1, 13000, 1 / 88.42)),
    *_simple(["29463-7"], "kg", 0.2, 650, ("[lb_av]", 0.5, 1400, 0.45359237)),
    *_simple(["8302-2"], "cm", 20, 275, ("[in_i]", 8, 108, 2.54), ("m", 0.2, 2.75, 100.0)),
]

CREATININE_CODES = ("2160-0", "38483-4")
CREATININE_SUSPECT_ABOVE = 20.0
