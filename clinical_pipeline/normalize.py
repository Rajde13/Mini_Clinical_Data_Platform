"""Apply the rules in rules.py to the raw tables, logging every row they touch."""
from .drugs import generic_name
from .privacy import IdentifierScanner
from .rules import (
    CREATININE_CODES, CREATININE_SUSPECT_ABOVE, MAX_TEXT_LENGTH, REQUIRED_COLUMNS, RULES,
    UNIT_ALIASES, UNIT_BANDS,
)

EVENT_FILES = {"conditions": "START", "medications": "START", "observations": "DATE"}

# A plain date or a full timestamp. The calendar date is used exactly as written:
# converting time zones could move an event to a neighbouring day.
_DATE = (
    r"\d{4}-\d{2}-\d{2}"
    r"([T ]([01]\d|2[0-3]):[0-5]\d(:[0-5]\d(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?"
)


class Normalizer:
    def __init__(self, con):
        self.con = con
        con.execute("CREATE TABLE changes (file VARCHAR, rule VARCHAR, affected BIGINT)")
        con.execute(
            f"CREATE MACRO to_day(s) AS CASE WHEN regexp_full_match(s, '{_DATE}') "
            "THEN try_cast(left(s, 10) AS DATE) END"
        )
        # Whole years between two dates. Someone born on 29 February turns a year older on 1 March.
        con.execute(
            "CREATE MACRO age_on(born, d) AS year(d) - year(born) - "
            "CASE WHEN (month(d), day(d)) < (month(born), day(born)) THEN 1 ELSE 0 END"
        )

    def run(self) -> IdentifierScanner:
        for name in REQUIRED_COLUMNS:
            self._drop_exact_duplicates(name)
        self.scanner = self._build_scanner()  # before rejections, so rejected people are covered
        self._patients()
        for name, date_column in EVENT_FILES.items():
            self._events(name, date_column)
        for name in ("conditions", "medications"):
            self._stop_dates(name)
        self._remove_unscannable()
        self._remove_identifiers()
        self._drugs()
        self._lab_values()
        return self.scanner

    # -- logging ---------------------------------------------------------------

    def _drop(self, name: str, rule: str, where: str) -> None:
        """Take rows out of the dataset and record file, line and reason, never the content."""
        assert RULES[rule][0] in ("rejected", "removed")
        self.con.execute(f"INSERT INTO rejects SELECT '{name}', line, '{rule}' FROM raw_{name} WHERE {where}")
        self.con.execute(f"DELETE FROM raw_{name} WHERE {where}")

    def _count(self, name: str, rule: str, where: str) -> None:
        assert RULES[rule][0] in ("changed", "flagged")
        self.con.execute(
            f"INSERT INTO changes SELECT '{name}', '{rule}', count(*) FROM raw_{name} WHERE {where}"
        )

    # -- all files -------------------------------------------------------------

    def _drop_exact_duplicates(self, name: str) -> None:
        self.con.execute(
            f"CREATE OR REPLACE TEMP TABLE repeats AS SELECT line FROM raw_{name} "
            f"QUALIFY row_number() OVER (PARTITION BY fingerprint ORDER BY line) > 1"
        )
        self._drop(name, "exact_duplicate", "line IN (SELECT line FROM repeats)")

    def _build_scanner(self) -> IdentifierScanner:
        def values(sql):
            return {row[0] for row in self.con.execute(sql).fetchall() if row[0]}

        ids = values(
            "SELECT unnest([Id, SSN, DRIVERS, PASSPORT]) FROM raw_patients UNION "
            + " UNION ".join(f"SELECT unnest([PATIENT, ENCOUNTER]) FROM raw_{n}" for n in EVENT_FILES)
            + " UNION SELECT PAYER FROM raw_medications"
        )
        names = values("SELECT unnest([FIRST, LAST, MAIDEN]) FROM raw_patients")
        return IdentifierScanner(ids, names, values("SELECT ADDRESS FROM raw_patients"))

    # -- patients --------------------------------------------------------------

    def _patients(self) -> None:
        self.con.execute("CREATE TABLE listed_ids AS SELECT DISTINCT Id FROM raw_patients WHERE Id IS NOT NULL")
        self._drop("patients", "missing_patient_id", "Id IS NULL")
        self.con.execute(
            "CREATE TEMP TABLE clashes AS SELECT Id FROM raw_patients GROUP BY Id HAVING count(*) > 1"
        )
        self._drop("patients", "conflicting_patient_id", "Id IN (SELECT Id FROM clashes)")
        self._drop(
            "patients", "invalid_birth_date",
            "to_day(BIRTHDATE) IS NULL OR to_day(BIRTHDATE) > current_date",
        )
        bad_death = "DEATHDATE IS NOT NULL AND coalesce(to_day(DEATHDATE) < to_day(BIRTHDATE), true)"
        self._count("patients", "invalid_death_date", bad_death)
        self.con.execute(f"UPDATE raw_patients SET DEATHDATE = NULL WHERE {bad_death}")
        self.con.execute(
            "CREATE TABLE people AS SELECT Id, to_day(BIRTHDATE) AS born, to_day(DEATHDATE) AS died "
            "FROM raw_patients"
        )

    # -- conditions, medications, observations ---------------------------------

    def _events(self, name: str, date_column: str) -> None:
        self._drop(name, "missing_patient_id", "PATIENT IS NULL")
        self._drop(name, "unknown_patient", "PATIENT NOT IN (SELECT Id FROM listed_ids)")
        self._drop(name, "patient_rejected", "PATIENT NOT IN (SELECT Id FROM people)")
        # One day of grace, because timestamps may be ahead of this computer's time zone.
        self._drop(
            name, "invalid_date",
            f"to_day({date_column}) IS NULL OR to_day({date_column}) > current_date + 1",
        )
        self.con.execute(
            f"CREATE OR REPLACE TABLE raw_{name} AS SELECT e.*, to_day(e.{date_column}) AS on_day, "
            f"p.born, coalesce(to_day(e.{date_column}) > p.died, false) AS after_death "
            f"FROM raw_{name} e JOIN people p ON p.Id = e.PATIENT"
        )
        self._drop(name, "before_birth", "on_day < born")
        self._drop(name, "missing_code", "CODE IS NULL")
        self._count(name, "after_death", "after_death")

    def _stop_dates(self, name: str) -> None:
        self._count(name, "open_ended", "STOP IS NULL")
        invalid = "STOP IS NOT NULL AND to_day(STOP) IS NULL"
        # Compared as timestamps when the day is the same, so same-day reversals are seen too.
        reversed_ = (
            "to_day(STOP) < on_day OR (to_day(STOP) = on_day AND "
            "coalesce(try_cast(STOP AS TIMESTAMP) < try_cast(START AS TIMESTAMP), false))"
        )
        self._count(name, "invalid_stop_date", invalid)
        self._count(name, "stop_before_start", reversed_)
        self.con.execute(f"UPDATE raw_{name} SET STOP = NULL WHERE ({invalid}) OR ({reversed_})")
        self.con.execute(f"ALTER TABLE raw_{name} ADD COLUMN stop_day DATE")
        self.con.execute(f"UPDATE raw_{name} SET stop_day = to_day(STOP)")

    # -- free text -------------------------------------------------------------

    def _remove_unscannable(self) -> None:
        self._drop("observations", "unscannable_value", f"length(VALUE) > {MAX_TEXT_LENGTH}")

    def _remove_identifiers(self) -> None:
        """Look for names, addresses and ID numbers in every column that gets published."""
        published = {
            "conditions": ["CODE"],
            "medications": ["CODE", "REASONCODE"],
            "observations": ["CODE", "UNITS", "VALUE"],
        }
        for name, columns in published.items():
            for column in columns:
                self._mark_text(name, column)
                self._drop(name, "identifier_in_text", f"{column} IN (SELECT text FROM bad_text)")
            self._mark_text(name, "DESCRIPTION")
            if name == "medications":  # the drug name comes from the description
                self._drop(name, "identifier_in_text", "DESCRIPTION IN (SELECT text FROM bad_text)")
            else:
                withheld = "DESCRIPTION IN (SELECT text FROM bad_text)"
                self._count(name, "description_withheld", withheld)
                self.con.execute(f"UPDATE raw_{name} SET DESCRIPTION = NULL WHERE {withheld}")

    def _mark_text(self, name: str, column: str) -> None:
        texts = self.con.execute(
            f"SELECT DISTINCT {column} FROM raw_{name} WHERE {column} IS NOT NULL "
            f"AND try_cast({column} AS DOUBLE) IS NULL"
        ).fetchall()
        # Plain numbers are skipped above, so all-digit identifiers are matched here.
        bad = [t for (t,) in texts if self.scanner.found_in(t)]
        numbers = self.con.execute(
            f"SELECT DISTINCT {column} FROM raw_{name} WHERE length({column}) >= 7 "
            f"AND try_cast({column} AS DOUBLE) IS NOT NULL"
        ).fetchall()
        bad += [t for (t,) in numbers if t in self.scanner.words]
        self.con.execute("CREATE OR REPLACE TEMP TABLE bad_text (text VARCHAR)")
        if bad:
            self.con.executemany("INSERT INTO bad_text VALUES (?)", [(t,) for t in bad])

    # -- medications -----------------------------------------------------------

    def _drugs(self) -> None:
        self._drop("medications", "missing_drug_name", "DESCRIPTION IS NULL")
        self.con.execute("CREATE TABLE drug_names (description VARCHAR, drug VARCHAR, recognised BOOLEAN)")
        names = self.con.execute("SELECT DISTINCT DESCRIPTION FROM raw_medications").fetchall()
        if names:
            self.con.executemany(
                "INSERT INTO drug_names VALUES (?, ?, ?)", [(d, *generic_name(d)) for (d,) in names]
            )
        self._count("medications", "drug_name_changed",
                    "DESCRIPTION IN (SELECT description FROM drug_names WHERE description <> drug)")
        self._count("medications", "drug_name_unrecognised",
                    "DESCRIPTION IN (SELECT description FROM drug_names WHERE NOT recognised)")

    # -- observations ----------------------------------------------------------

    def _lab_values(self) -> None:
        con, table = self.con, "observations"
        con.execute(
            "CREATE TABLE bands (code VARCHAR, unit VARCHAR, low DOUBLE, high DOUBLE, "
            "canonical VARCHAR, factor DOUBLE, plus DOUBLE, rule VARCHAR)"
        )
        con.executemany("INSERT INTO bands VALUES (?, ?, ?, ?, ?, ?, ?, ?)", UNIT_BANDS)
        con.execute("CREATE TABLE aliases (written VARCHAR, unit VARCHAR)")
        con.executemany("INSERT INTO aliases VALUES (?, ?)", list(UNIT_ALIASES.items()))

        fixed = ", ".join(f"'{code}'" for code in sorted({band[0] for band in UNIT_BANDS}))

        self._drop(table, "blank_value", "VALUE IS NULL")
        con.execute(
            "CREATE OR REPLACE TABLE raw_observations AS SELECT o.*, "
            "CASE WHEN a.written IS NOT NULL THEN a.unit ELSE o.UNITS END AS unit, "
            f"o.CODE IN ({fixed}) AS fixed_unit, "
            "(coalesce(lower(o.TYPE), '') = 'numeric' OR fixed_unit) AS is_number, "
            "CASE WHEN is_number THEN try_cast(o.VALUE AS DOUBLE) END AS number, "
            "NULL::VARCHAR AS unit_rule "
            "FROM raw_observations o LEFT JOIN aliases a ON a.written = o.UNITS"
        )
        self._drop(table, "non_numeric_value", "is_number AND (number IS NULL OR NOT isfinite(number))")
        con.execute(
            "UPDATE raw_observations SET unit_rule = 'unit_spelling' "
            "WHERE is_number AND UNITS IS NOT NULL AND unit IS DISTINCT FROM UNITS"
        )

        # Tests with a fixed unit
        self._drop(table, "missing_unit", "fixed_unit AND unit IS NULL")
        self._drop(table, "unsupported_unit", "fixed_unit AND (CODE, unit) NOT IN (SELECT (code, unit) FROM bands)")
        con.execute(
            "UPDATE raw_observations o SET number = round(o.number * b.factor + b.plus, 4), "
            "unit = b.canonical, unit_rule = coalesce(b.rule, o.unit_rule), fixed_unit = false "
            "FROM bands b WHERE o.fixed_unit AND b.code = o.CODE AND b.unit = o.unit "
            "AND o.number BETWEEN b.low AND b.high"
        )
        self._drop(table, "implausible_value", "fixed_unit")  # no range matched

        # Every other numeric test keeps its most common unit
        con.execute(
            "CREATE TEMP TABLE usual_unit AS SELECT CODE AS code, unit FROM raw_observations "
            "WHERE is_number AND unit IS NOT NULL GROUP BY CODE, unit "
            "QUALIFY row_number() OVER (PARTITION BY CODE ORDER BY count(*) DESC, unit) = 1"
        )
        self._drop(table, "missing_unit",
                   "is_number AND unit IS NULL AND CODE IN (SELECT code FROM usual_unit)")
        self._drop(table, "unsupported_unit",
                   "is_number AND unit IS NOT NULL AND (CODE, unit) NOT IN (SELECT (code, unit) FROM usual_unit)")

        for rule in ("unit_converted", "unit_mislabelled", "unit_spelling"):
            self._count(table, rule, f"unit_rule = '{rule}'")
        codes = ", ".join(f"'{c}'" for c in CREATININE_CODES)
        suspect = f"CODE IN ({codes}) AND number > {CREATININE_SUSPECT_ABOVE}"
        self._count(table, "extreme_value", suspect)
        con.execute("ALTER TABLE raw_observations ADD COLUMN suspect BOOLEAN DEFAULT false")
        con.execute(f"UPDATE raw_observations SET suspect = true WHERE {suspect}")
