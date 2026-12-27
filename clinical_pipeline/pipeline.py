"""The whole run: load, normalize, make private, check for leaks, publish."""
import json
import os
import time
from pathlib import Path

import duckdb
import pyarrow as pa

from .ingest import PipelineError, load_folder
from .normalize import EVENT_FILES, Normalizer
from .privacy import MAX_AGE, IdentifierScanner, Pseudonymizer, load_key
from .rules import RULES

DATABASE = "clinical.duckdb"
REJECTS = "rejected_rows.csv"
REPORT = "report.json"


def run_pipeline(data: Path, out: Path, key_file: Path | None = None) -> dict:
    """Clean the folder `data` into `out`. Nothing is published unless every check passes."""
    started = time.perf_counter()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    # Written under draft names first, so a failed run leaves the previous output as it was.
    draft, draft_rejects = out / f"{DATABASE}.draft", out / f"{REJECTS}.draft"
    _discard(draft, draft_rejects)

    con = duckdb.connect(":memory:")
    try:
        con.execute("SET temp_directory = ''")  # never spill raw patient data to disk
        con.execute("SET preserve_insertion_order = false")
        rows_read = load_folder(con, data)
        scanner = Normalizer(con).run()
        con.execute(f"ATTACH {_quoted(draft)} AS clean")
        _publish_tables(con, Pseudonymizer(load_key(key_file)))
        report = _report(con, rows_read)
        _check_for_leaks(con, scanner)
        con.execute(
            f"COPY (SELECT * FROM clean.rejected_rows ORDER BY ALL) TO {_quoted(draft_rejects)} (FORMAT csv, HEADER)"
        )
        con.execute("DETACH clean")
    except Exception:
        con.close()
        _discard(draft, draft_rejects)
        raise
    con.close()

    try:
        os.replace(draft, out / DATABASE)
    except PermissionError:
        _discard(draft, draft_rejects)
        raise PipelineError(f"{out / DATABASE} is in use. Stop the web server, then run again.") from None
    os.replace(draft_rejects, out / REJECTS)
    report["seconds"] = round(time.perf_counter() - started, 1)
    (out / REPORT).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def _discard(*paths: Path) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def _quoted(path: Path) -> str:
    """A path as an SQL string."""
    return "'" + path.as_posix().replace("'", "''") + "'"


def _publish_tables(con, pseudonymizer: Pseudonymizer) -> None:
    con.create_function("token", pseudonymizer.token, ["VARCHAR", "VARCHAR"], "VARCHAR")
    con.create_function("shift_days", pseudonymizer.shift_days, ["VARCHAR"], "INTEGER")
    con.execute(
        "CREATE TABLE ids AS SELECT Id AS raw, token('P', Id) AS id, shift_days(Id) AS shift FROM people"
    )
    con.execute(
        "CREATE TABLE encounters AS SELECT raw, token('E', raw) AS id FROM ("
        + " UNION ".join(f"SELECT ENCOUNTER AS raw FROM raw_{n} WHERE ENCOUNTER IS NOT NULL" for n in EVENT_FILES)
        + ")"
    )
    con.execute(
        "CREATE TABLE payers AS SELECT raw, token('Y', raw) AS id FROM "
        "(SELECT DISTINCT PAYER AS raw FROM raw_medications WHERE PAYER IS NOT NULL)"
    )

    # Ages are worked out from the real dates. Shifting can move a birthday by a day
    # around leap years, which could push someone across an age limit.
    age = "least(age_on(e.born, e.on_day), {})::INTEGER".format(MAX_AGE)

    # Birth dates, places, coordinates and spending are left out: they can single out a person.
    # A race recorded for fewer than 10 people is published as "other".
    con.execute(
        f"""CREATE TABLE clean.patients AS
        SELECT i.id AS patient_id,
               token('N', concat_ws('|', r.PREFIX, r.FIRST, r.LAST, r.SUFFIX, r.MAIDEN)) AS name_id,
               CASE WHEN r.ADDRESS IS NOT NULL THEN token('A', concat_ws('|', r.ADDRESS, r.CITY, r.STATE, r.ZIP)) END AS address_id,
               CASE WHEN r.SSN IS NOT NULL THEN token('S', r.SSN) END AS ssn_id,
               CASE WHEN r.DRIVERS IS NOT NULL THEN token('D', r.DRIVERS) END AS drivers_id,
               CASE WHEN r.PASSPORT IS NOT NULL THEN token('T', r.PASSPORT) END AS passport_id,
               CASE WHEN r.GENDER IN ('M', 'F') THEN r.GENDER ELSE 'unknown' END AS gender,
               CASE WHEN r.RACE IS NULL THEN 'unknown'
                    WHEN count(*) OVER (PARTITION BY r.RACE) < 10 THEN 'other' ELSE r.RACE END AS race,
               p.died - i.shift AS death_date,
               least(age_on(p.born, p.died), {MAX_AGE})::INTEGER AS age_at_death
        FROM raw_patients r JOIN people p USING (Id) JOIN ids i ON i.raw = r.Id
        ORDER BY patient_id"""
    )
    joins = "JOIN ids i ON i.raw = e.PATIENT LEFT JOIN encounters n ON n.raw = e.ENCOUNTER"
    con.execute(
        f"""CREATE TABLE clean.conditions AS
        SELECT i.id AS patient_id, n.id AS encounter_id, e.CODE AS code,
               e.on_day - i.shift AS start_date, e.stop_day - i.shift AS stop_date,
               {age} AS age_at_start, e.after_death
        FROM raw_conditions e {joins} ORDER BY ALL"""
    )
    con.execute(
        f"""CREATE TABLE clean.medications AS
        SELECT i.id AS patient_id, n.id AS encounter_id, y.id AS payer_id, e.CODE AS code, d.drug,
               e.on_day - i.shift AS start_date, e.stop_day - i.shift AS stop_date,
               {age} AS age_at_start, e.REASONCODE AS reason_code, e.after_death
        FROM raw_medications e {joins} LEFT JOIN payers y ON y.raw = e.PAYER
        JOIN drug_names d ON d.description = e.DESCRIPTION ORDER BY ALL"""
    )
    con.execute(
        f"""CREATE TABLE clean.observations AS
        SELECT i.id AS patient_id, n.id AS encounter_id, e.CODE AS code,
               e.on_day - i.shift AS observed_date, e.number AS value_number,
               CASE WHEN NOT e.is_number THEN e.VALUE END AS value_text,
               e.unit, {age} AS age_at_test, e.after_death, e.suspect
        FROM raw_observations e {joins} ORDER BY code, patient_id, observed_date"""
    )
    # One description per code: the most common wording.
    con.execute(
        "CREATE TABLE clean.codes AS "
        + " UNION ALL ".join(
            f"SELECT '{kind}' AS kind, CODE AS code, mode(DESCRIPTION ORDER BY DESCRIPTION) AS description "
            f"FROM raw_{name} GROUP BY CODE"
            for kind, name in (("diagnosis", "conditions"), ("lab", "observations"))
        )
    )
    con.execute("CREATE TABLE clean.rejected_rows AS SELECT * FROM rejects")


def _report(con, rows_read: dict[str, int]) -> dict:
    """Rows in, rows out and rows touched by each rule. Fails if any row is unaccounted for."""
    lost = dict(con.execute("SELECT file, count(*) FROM rejects GROUP BY file").fetchall())
    files = []
    for name, read in rows_read.items():
        kept = con.execute(f"SELECT count(*) FROM clean.{name}").fetchone()[0]
        out = lost.get(name, 0)
        if kept + out != read:
            raise PipelineError(f"{name}: read {read} rows but kept {kept} and logged {out}")
        files.append({"file": name, "read": read, "kept": kept, "left_out": out})
    touched = con.execute(
        "SELECT file, rule, count(*) AS n FROM rejects GROUP BY ALL UNION ALL "
        "SELECT file, rule, sum(affected)::BIGINT FROM changes GROUP BY ALL HAVING sum(affected) > 0 "
        "ORDER BY file, n DESC, rule"
    ).fetchall()
    rules = [
        {"file": f, "rule": r, "action": RULES[r][0], "rows": n, "why": RULES[r][1]} for f, r, n in touched
    ]
    return {"files": files, "rules": rules}


def _check_for_leaks(con, scanner: IdentifierScanner) -> None:
    """Search every text column about to be published for identifiers from the input."""
    con.execute("CREATE TEMP TABLE known (word VARCHAR)")
    con.register("words", pa.table({"word": pa.array(sorted(scanner.words), pa.string())}))
    con.execute("INSERT INTO known SELECT word FROM words")
    con.unregister("words")
    columns = con.execute(
        "SELECT table_name, column_name FROM duckdb_columns() "
        "WHERE database_name = 'clean' AND data_type = 'VARCHAR'"
    ).fetchall()
    for table, column in columns:
        exact = con.execute(
            f"SELECT count(*) FROM clean.{table} WHERE {column} IN (SELECT word FROM known)"
        ).fetchone()[0]
        # Made-up IDs were just compared exactly; other text is also searched word by word.
        texts = [] if column.endswith("_id") else con.execute(
            f"SELECT DISTINCT {column} FROM clean.{table} WHERE {column} IS NOT NULL"
        ).fetchall()
        if exact or any(scanner.found_in(t) for (t,) in texts):
            raise PipelineError(f"Privacy check failed: an identifier was found in {table}.{column}")
