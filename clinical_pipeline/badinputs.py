"""Deliberately bad inputs, run through the real pipeline and query engine.

The test folder is generated here from invented people, so it needs no patient data.
"""
import csv
import tempfile
from pathlib import Path

import duckdb
from pydantic import ValidationError

from .ingest import PipelineError
from .pipeline import run_pipeline
from .query import CountQuery, QueryEngine, RESEARCH_QUESTION
from .rules import REQUIRED_COLUMNS

DIABETES, HBA1C = "44054006", "4548-4"
METFORMIN = "24 HR Metformin hydrochloride 500 MG Extended Release Oral Tablet"


class Folder:
    """A small data folder with the real layout. Each person qualifies for the research question."""

    def __init__(self, people: int = 12):
        self.rows = {name: [] for name in REQUIRED_COLUMNS}
        for number in range(people):
            self.person(number)

    def add(self, file: str, **values) -> int:
        """Add a row and return the line it will have in the CSV file."""
        self.rows[file].append({c: values.get(c, "") for c in REQUIRED_COLUMNS[file]})
        return len(self.rows[file]) + 1

    def person(self, number: int, born="1960-05-01", hba1c_day="2011-01-01", hba1c="6.5") -> str:
        pid = f"test-patient-{number:04d}"
        self.add("patients", Id=pid, BIRTHDATE=born, SSN=f"999-00-{number:04d}", FIRST=f"Testname{number}",
                 LAST=f"Sample{number}", ADDRESS=f"{number} Example Street", GENDER="F", RACE="white")
        self.add("conditions", START="2009-01-01", PATIENT=pid, ENCOUNTER=f"visit-{number:04d}",
                 CODE=DIABETES, DESCRIPTION="Diabetes")
        self.add("medications", START="2010-01-01T23:30:00Z", PATIENT=pid, PAYER="payer-0001",
                 ENCOUNTER=f"visit-{number:04d}", CODE="860975", DESCRIPTION=METFORMIN)
        self.lab(pid, hba1c, "%", hba1c_day)
        return pid

    def lab(self, pid, value, unit, day="2011-01-01", code=HBA1C, kind="numeric", name="Hemoglobin A1c") -> int:
        return self.add("observations", DATE=f"{day}T08:00:00Z" if len(day) == 10 else day, PATIENT=pid,
                        CODE=code, DESCRIPTION=name, VALUE=value, UNITS=unit, TYPE=kind)

    def bystander(self, number: int) -> None:
        """Someone with no diagnosis, drug or test, so a group is not the whole dataset."""
        self.add("patients", Id=f"bystander-{number:04d}", BIRTHDATE="1970-01-01", GENDER="M", RACE="white")

    def write(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        for name, rows in self.rows.items():
            with open(folder / f"{name}.csv", "w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, REQUIRED_COLUMNS[name])
                writer.writeheader()
                writer.writerows(rows)
        return folder


def run_bad_inputs() -> list[dict]:
    """Run every case and say what went in, what should happen and what did happen."""
    with tempfile.TemporaryDirectory(prefix="bad-inputs-") as temp:
        root = Path(temp)
        return _bad_rows(root) + [_missing_column(root)] + _bad_queries(root)


def _result(name, given, expected, observed, passed) -> dict:
    return {"name": name, "given": given, "expected": expected, "observed": observed, "passed": passed}


def _bad_rows(root: Path) -> list[dict]:
    folder = Folder()
    pid = "test-patient-0000"
    converted = folder.person(500, hba1c="48")
    folder.rows["observations"][-1]["UNITS"] = "mmol/mol"
    cases = [
        ("Lab result in the wrong unit", "HbA1c of 6.5 mg/dL", "observations", "unsupported_unit",
         folder.lab(pid, "6.5", "mg/dL", "2012-01-01")),
        ("Right unit, impossible value", "HbA1c of 65 %", "observations", "implausible_value",
         folder.lab(pid, "65", "%", "2012-01-02")),
        ("Impossible date", "Diagnosis dated 2021-02-30", "conditions", "invalid_date",
         folder.add("conditions", START="2021-02-30", PATIENT=pid, CODE=DIABETES, DESCRIPTION="Diabetes")),
        ("Record for an unknown patient", "HbA1c for an ID missing from patients.csv", "observations", "unknown_patient",
         folder.lab("nobody-9999", "6.5", "%")),
        ("Test before birth", "HbA1c dated 1950 for someone born in 1960", "observations", "before_birth",
         folder.lab(pid, "6.5", "%", "1950-01-01")),
        ("Patient's name inside a result", "Text result naming a patient", "observations", "identifier_in_text",
         folder.lab(pid, "Seen with Testname3 Sample3", "", "2012-01-03", code="note", kind="text", name="Note")),
    ]
    run_pipeline(folder.write(root / "rows"), root / "rows-out", root / "key")
    with open(root / "rows-out" / "rejected_rows.csv", encoding="utf-8") as handle:
        logged = {(r["file"], int(r["line"])): r["rule"] for r in csv.DictReader(handle)}

    results = []
    for name, given, file, rule, line in cases:
        found = logged.get((file, line))
        observed = f"Rejected and logged as {found} ({file}.csv, line {line})" if found else "Row was accepted"
        results.append(_result(name, given, f"Reject as {rule}", observed, found == rule))

    con = duckdb.connect(str(root / "rows-out" / "clinical.duckdb"), read_only=True)
    values = con.execute("SELECT value_number, unit FROM observations WHERE code = ? AND value_number <> 6.5",
                         [HBA1C]).fetchall()
    con.close()
    observed = ", ".join(f"Stored as {v:g} {u}" for v, u in values) or "Not stored"
    results.insert(1, _result("Convertible unit", "HbA1c of 48 mmol/mol", "Convert to 6.543 %", observed,
                              values == [(6.543, "%")]))
    return results


def _missing_column(root: Path) -> dict:
    folder = Folder(1).write(root / "column")
    path = folder / "observations.csv"
    path.write_text(path.read_text(encoding="utf-8").replace("UNITS", "UNIT", 1), encoding="utf-8")
    expected = "Stop the run and name the column"
    try:
        run_pipeline(folder, root / "column-out", root / "key")
    except PipelineError as error:
        left = (root / "column-out" / "clinical.duckdb").exists()
        return _result("Missing column", "observations.csv without UNITS", expected, f"Stopped: {error}",
                       "UNITS" in str(error) and not left)
    return _result("Missing column", "observations.csv without UNITS", expected, "Run finished", False)


def _bad_queries(root: Path) -> list[dict]:
    folder = Folder()
    for number in range(20):
        folder.bystander(number)
    folder.person(900, hba1c_day="2010-01-01")  # tested only on the day metformin started
    lone = "test-patient-0900"
    folder.add("conditions", START="2015-01-01", PATIENT=lone, CODE="rare-1", DESCRIPTION="Rare disease")
    run_pipeline(folder.write(root / "queries"), root / "queries-out", root / "key")
    engine = QueryEngine(root / "queries-out" / "clinical.duckdb")
    try:
        results = []
        answer = engine.count(CountQuery.model_validate({"diagnosis": {"code": "rare-1"}}))
        results.append(_result("Query matching one person", "Count patients with a disease only one person has",
                               "Refuse", answer.message, answer.status == "refused"))
        try:
            CountQuery.model_validate({"diagnosis": {"code": DIABETES}, "patient_id": lone})
            observed, passed = "Query was accepted", False
        except ValidationError:
            observed, passed = "Refused: patient_id is not a filter that exists", True
        results.append(_result("Query naming a patient", "Diabetes count filtered by patient_id", "Refuse", observed, passed))
        first = engine.count(RESEARCH_QUESTION)
        # Including the same-day test adds exactly one person to the group.
        wider = RESEARCH_QUESTION.model_copy(deep=True)
        wider.lab.after_first_drug = False
        second = engine.count(wider)
        results.append(_result(
            "Two queries that expose one person",
            "The research question, then the same question with tests from any date allowed",
            "Answer the first, refuse the second", f"First: {first.count} patients. Second: {second.message}",
            first.count == 12 and second.status == "refused",
        ))
        return results
    finally:
        engine.close()
