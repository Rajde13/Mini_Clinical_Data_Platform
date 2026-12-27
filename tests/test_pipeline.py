import csv
import json

import duckdb
import pytest
from verify_answer import answer as independent_answer

from clinical_pipeline.badinputs import DIABETES, METFORMIN, Folder, run_bad_inputs
from clinical_pipeline.ingest import PipelineError
from clinical_pipeline.pipeline import run_pipeline
from clinical_pipeline.query import RESEARCH_QUESTION, QueryEngine


@pytest.fixture
def run(tmp_path):
    """Run a Folder through the pipeline; returns (report, connection)."""
    open_connections = []

    def go(folder, name="a"):
        report = run_pipeline(folder.write(tmp_path / name), tmp_path / f"{name}-out", tmp_path / "key")
        con = duckdb.connect(str(tmp_path / f"{name}-out" / "clinical.duckdb"), read_only=True)
        open_connections.append(con)
        return report, con

    yield go
    for con in open_connections:
        con.close()


def rules(report):
    return {(r["file"], r["rule"]): r["rows"] for r in report["rules"]}


def group_size(con):
    """The research answer without the under-10 limit, so small test folders can be used."""
    engine = QueryEngine.__new__(QueryEngine)
    engine._con = con
    return len(engine._matching(RESEARCH_QUESTION))


def test_every_bad_input_is_handled():
    failed = [r for r in run_bad_inputs() if not r["passed"]]
    assert not failed


def test_question_boundaries(run, tmp_path):
    folder = Folder(0)
    folder.person(1)  # counts
    folder.person(2, hba1c="5.7")  # exactly 5.7 is not above 5.7
    folder.person(3, hba1c_day="2010-01-01")  # same day as metformin
    folder.person(4, hba1c_day="2010-01-02")  # next day counts
    folder.person(5, born="1992-01-01")  # 18th birthday on the metformin date counts
    folder.person(6, born="1992-01-02")  # turns 18 the day after
    folder.person(7, hba1c_day="2009-12-31")  # before metformin
    _, con = run(folder)
    assert group_size(con) == 3 == independent_answer(tmp_path / "a")


def test_diagnosis_may_come_after_metformin_and_earliest_dose_is_used(run):
    folder = Folder(0)
    pid = folder.person(1, hba1c_day="2009-06-01")
    folder.rows["conditions"][0]["START"] = "2015-01-01"
    folder.add("medications", START="2009-05-01T00:00:00Z", PATIENT=pid, CODE="1", DESCRIPTION=METFORMIN)
    assert group_size(run(folder)[1]) == 1


def test_leap_day_birthday(run):
    folder = Folder(0)
    for number, day in ((1, "2018-02-28"), (2, "2018-03-01")):
        folder.person(number, born="2000-02-29", hba1c_day="2019-01-01")
        folder.rows["medications"][-1]["START"] = f"{day}T00:00:00Z"
    _, con = run(folder)
    assert con.execute("SELECT age_at_start FROM medications ORDER BY 1").fetchall() == [(17,), (18,)]


def test_dates_move_together_and_keep_their_gaps(run):
    _, con = run(Folder(3))
    gaps = con.execute(
        "SELECT m.start_date - c.start_date, o.observed_date - m.start_date, m.start_date "
        "FROM conditions c JOIN medications m USING (patient_id) JOIN observations o USING (patient_id)"
    ).fetchall()
    assert {g[:2] for g in gaps} == {(365, 365)}
    assert len({g[2] for g in gaps}) == 3 and all(str(g[2]) < "2010-01-01" for g in gaps)


def test_ids_are_the_same_in_a_second_run(run):
    query = "SELECT patient_id, name_id FROM patients ORDER BY 1"
    assert run(Folder(), "a")[1].execute(query).fetchall() == run(Folder(), "b")[1].execute(query).fetchall()


def test_only_full_repeats_are_removed(run):
    folder = Folder(1)
    pid = "test-patient-0000"
    folder.lab(pid, "6.5", "%")  # same as the row person() wrote
    folder.lab(pid, "6.6", "%")  # same test and time, other value
    report, con = run(folder)
    assert rules(report)["observations", "exact_duplicate"] == 1
    assert con.execute("SELECT count(*) FROM observations").fetchall() == [(2,)]


def test_mislabelled_units_and_blanks(run):
    folder = Folder(1)
    pid = "test-patient-0000"
    folder.lab(pid, "70", "g/dL", code="2885-2")
    folder.lab(pid, "7.1", "g/dL", code="2885-2")
    folder.lab(pid, "2.7", "g/L", code="10834-0")
    folder.lab(pid, "", "%")
    folder.lab(pid, "high", "%")
    folder.lab(pid, "6.5", "", day="2014-01-01")
    folder.lab(pid, "1", "a", code="x"), folder.lab(pid, "2", "a", code="x"), folder.lab(pid, "3", "b", code="x")
    report, con = run(folder)
    stored = con.execute("SELECT code, value_number, unit FROM observations ORDER BY ALL").fetchall()
    assert stored == [("10834-0", 2.7, "g/dL"), ("2885-2", 7.0, "g/dL"), ("2885-2", 7.1, "g/dL"),
                      ("4548-4", 6.5, "%"), ("x", 1.0, "a"), ("x", 2.0, "a")]
    found = rules(report)
    assert found["observations", "unit_mislabelled"] == 2
    for rule in ("blank_value", "non_numeric_value", "missing_unit", "unsupported_unit"):
        assert found["observations", rule] == 1


def test_bad_patients_take_their_records_with_them(run):
    folder = Folder(1)
    folder.person(1, born="1960-13-01")
    folder.person(2)
    folder.rows["patients"].append({**folder.rows["patients"][-1], "GENDER": "M"})
    report, con = run(folder)
    found = rules(report)
    assert found["patients", "invalid_birth_date"] == 1
    assert found["patients", "conflicting_patient_id"] == 2
    assert found["medications", "patient_rejected"] == 2
    assert con.execute("SELECT count(*) FROM patients").fetchall() == [(1,)]


def test_stop_dates_are_blanked_not_rejected(run):
    folder = Folder(1)
    for stop in ("2009-01-01", "2010-02-31", "2012-01-01"):
        folder.add("conditions", START="2010-01-01", STOP=stop, PATIENT="test-patient-0000", CODE=DIABETES)
    report, con = run(folder)
    assert rules(report)["conditions", "stop_before_start"] == 1
    assert rules(report)["conditions", "invalid_stop_date"] == 1
    assert con.execute("SELECT count(*), count(stop_date) FROM conditions").fetchall() == [(4, 1)]


def test_malformed_rows_are_logged_by_line(tmp_path):
    folder = Folder(1).write(tmp_path / "in")
    with open(folder / "conditions.csv", "a", encoding="utf-8") as handle:
        handle.write("2010-01-01,too,short\n")
    run_pipeline(folder, tmp_path / "out", tmp_path / "key")
    with open(tmp_path / "out" / "rejected_rows.csv", encoding="utf-8") as handle:
        assert list(csv.DictReader(handle)) == [{"file": "conditions", "line": "3", "rule": "malformed_row"}]


def test_no_raw_identifier_in_any_output_file(tmp_path):
    folder = Folder(12)
    folder.lab("test-patient-0001", "Sample1 called from 1 Example Street", "", code="n", kind="text")
    folder.add("conditions", START="2010-01-01", PATIENT="test-patient-0001", CODE="n2", DESCRIPTION="Testname4's rash")
    folder.add("medications", START="2010-01-01", PATIENT="test-patient-0001", CODE="n3", DESCRIPTION="Sample5 pill")
    run_pipeline(folder.write(tmp_path / "in"), tmp_path / "out", tmp_path / "key")
    raw = [str(p[c]) for p in folder.rows["patients"] for c in ("Id", "SSN", "FIRST", "ADDRESS")]
    with duckdb.connect(str(tmp_path / "out" / "clinical.duckdb"), read_only=True) as con:
        tables = [t for (t,) in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()]
        text = "\n".join(str(con.execute(f"SELECT * FROM {t}").fetchall()) for t in tables)
    text += "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "out").iterdir() if p.suffix != ".duckdb")
    assert not [r for r in raw if r in text]


def test_failed_run_keeps_the_previous_output(tmp_path):
    out = tmp_path / "out"
    run_pipeline(Folder(1).write(tmp_path / "in"), out, tmp_path / "key")
    before = (out / "clinical.duckdb").read_bytes()
    (tmp_path / "in" / "medications.csv").unlink()
    with pytest.raises(PipelineError, match="medications.csv"):
        run_pipeline(tmp_path / "in", out, tmp_path / "key")
    assert (out / "clinical.duckdb").read_bytes() == before
    assert json.loads((out / "report.json").read_text())["files"]
