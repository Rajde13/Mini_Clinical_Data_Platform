import pytest

from clinical_pipeline.drugs import generic_name
from clinical_pipeline.privacy import MAX_SHIFT_DAYS, IdentifierScanner, Pseudonymizer


@pytest.mark.parametrize("written, generic", [
    ("24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet", "metformin"),
    ("Metformin hydrochloride 850 MG / sitagliptin 50 MG Oral Tablet", "metformin / sitagliptin"),
    ("Glucophage 500 MG Oral Tablet", "metformin"),
    ("amLODIPine 2.5 MG Oral Tablet", "amlodipine"),
    ("insulin human  isophane 70 UNT/ML / Regular Insulin  Human 30 UNT/ML Injectable Suspension [Humulin]",
     "insulin human"),
    ("Acetaminophen/Hydrocodone", "acetaminophen / hydrocodone"),
    ("Vitamin B 12 5 MG/ML Injectable Solution", "cyanocobalamin"),
    ("Sodium Chloride 9 MG/ML Injectable Solution", "sodium chloride"),
    ("Penicillin V Potassium 500 MG Oral Tablet", "penicillin v"),
    ("Yaz 28 Day Pack", "drospirenone / ethinyl estradiol"),
    ("NDA020503 200 ACTUAT Albuterol 0.09 MG/ACTUAT Metered Dose Inhaler", "albuterol"),
])
def test_generic_names(written, generic):
    assert generic_name(written).name == generic


def test_ids_are_stable_and_need_the_key():
    a, same, other = Pseudonymizer(b"k" * 32), Pseudonymizer(b"k" * 32), Pseudonymizer(b"z" * 32)
    assert a.token("P", "1") == same.token("P", "1") != other.token("P", "1")
    assert a.token("P", "1")[2:] != a.token("E", "1")[2:]
    assert all(1 <= a.shift_days(str(n)) <= MAX_SHIFT_DAYS for n in range(500))


@pytest.mark.parametrize("text, found", [
    ("Seen with Ann-Marie today", True), ("ssn 999-12-3456", True), ("call 617-555-0100", True),
    ("lives at 12 oak street", True), ("mail a@b.org", True), ("Cloudy urine (finding)", False),
    ("4548-4", False), (None, False),
])
def test_scanner(text, found):
    scanner = IdentifierScanner({"patient-1"}, {"Ann-Marie"}, {"12 Oak Street"})
    assert scanner.found_in(text) is found
