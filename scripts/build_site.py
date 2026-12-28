"""Build the public demo site: the same page, with invented patients and no server.

Usage: python scripts/build_site.py [folder]   (default: _site)

Everything published comes from people invented below, cleaned by the real pipeline.
The challenge data is never read.
"""
import json
import random
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import duckdb

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from clinical_pipeline.api import STATIC  # noqa: E402
from clinical_pipeline.badinputs import DIABETES, HBA1C, METFORMIN, Folder, run_bad_inputs  # noqa: E402
from clinical_pipeline.pipeline import DATABASE, run_pipeline  # noqa: E402
from clinical_pipeline.query import (  # noqa: E402
    MIN_COUNT, REFUSED_COMBINATION, REFUSED_SMALL, RESEARCH_QUESTION, QueryEngine,
)

PEOPLE = 600
NOTICE = (
    '<p class="notice">Demo with invented patients, so the numbers here are not the challenge answer. '
    '<a href="https://github.com/Rajde13/Mini_Clinical_Data_Platform">Code and write-up</a></p>'
)
NOTICE_STYLE = """
/* Added by scripts/build_site.py */
.notice { padding: .5rem var(--gutter); background: var(--field); font-size: .875rem; }
.notice a { color: inherit; }
"""

CONDITIONS = [("59621000", "Hypertension", .35), ("162864005", "Body mass index 30+ - obesity (finding)", .4),
              ("195967001", "Asthma", .12), ("271737000", "Anemia (disorder)", .2)]
DRUGS = [("314076", "lisinopril 10 MG Oral Tablet", .3), ("314231", "Simvastatin 10 MG Oral Tablet", .25),
         ("310798", "Hydrochlorothiazide 25 MG Oral Tablet", .2)]


def invented_folder(seed: int = 7) -> Folder:
    """Made-up people with the kinds of mistakes the real files contain."""
    rng = random.Random(seed)
    folder = Folder(0)
    for number in range(PEOPLE):
        pid, visit = f"demo-person-{number:04d}", f"demo-visit-{number:04d}"
        born = date(1930, 1, 1) + timedelta(days=rng.randrange(25000))
        folder.add("patients", Id=pid, BIRTHDATE=born.isoformat(), SSN=f"999-00-{number:04d}",
                   FIRST=f"Demofirst{number}", LAST=f"Demolast{number}", ADDRESS=f"{number} Example Street",
                   GENDER=rng.choice("MF"), RACE="white")

        def day(first=2008, last=2019) -> date:
            return date(rng.randint(first, last), rng.randint(1, 12), rng.randint(1, 28))

        def condition(code, name):
            folder.add("conditions", START=day().isoformat(), PATIENT=pid, ENCOUNTER=visit, CODE=code, DESCRIPTION=name)

        def drug(code, name, start):
            stop = start + timedelta(days=-3 if rng.random() < .03 else 365)
            folder.add("medications", START=f"{start}T09:00:00Z", STOP=rng.choice(["", f"{stop}T09:00:00Z"]),
                       PATIENT=pid, PAYER="demo-payer-1", ENCOUNTER=visit, CODE=code, DESCRIPTION=name)

        for code, name, share in CONDITIONS:
            if rng.random() < share:
                condition(code, name)
        for code, name, share in DRUGS:
            if rng.random() < share:
                drug(code, name, day())

        if number < 90:  # diabetes, metformin, and a later HbA1c; the first four were only tested before
            condition(DIABETES, "Diabetes")
            start = day(2010, 2015)
            drug("860975", METFORMIN, start)
            tested = start + timedelta(days=-90 if number < 4 else 180)
            folder.lab(pid, f"{rng.uniform(5.9 if number < 4 else 5.2, 8.4):.1f}", "%", tested.isoformat())
        elif rng.random() < .5:
            folder.lab(pid, f"{rng.uniform(4.6, 6.2):.1f}", "%", day().isoformat())

        folder.lab(pid, f"{rng.uniform(150, 195):.1f}", "cm", day().isoformat(), "8302-2", name="Body Height")
        protein = rng.uniform(6, 8)
        folder.lab(pid, f"{protein * 10 if rng.random() < .4 else protein:.1f}", "g/dL", day().isoformat(),
                   "2885-2", name="Total Protein")
        folder.lab(pid, f"{rng.uniform(70, 180):.0f}", rng.choice(["mg/dL", "mg/dl"]), day().isoformat(),
                   "2339-0", name="Glucose")

    observations = folder.rows["observations"]
    observations += [dict(row) for row in rng.sample(observations, 25)]  # exact repeats
    for number in range(12):
        folder.lab(f"nobody-{number:04d}", "6.1", "%", "2015-01-01")
        folder.lab("demo-person-0100", "6.1", "%", f"2015-02-{number + 30}")
        folder.lab("demo-person-0101", "", "%", f"2015-03-{number + 1:02d}")
    return folder


def people(database: Path) -> list[dict]:
    """What the browser needs to count: codes, first doses and test results. No IDs."""
    con = duckdb.connect(str(database), read_only=True)
    found = {p: {"diagnoses": [], "drugs": {}, "labs": {}}
             for (p,) in con.execute("SELECT patient_id FROM patients ORDER BY 1").fetchall()}
    for p, code in con.execute("SELECT DISTINCT patient_id, code FROM conditions ORDER BY ALL").fetchall():
        found[p]["diagnoses"].append(code)
    for p, drug, day, age in con.execute(
        "SELECT patient_id, name, min(date_diff('day', DATE '2000-01-01', start_date)), min(age_at_start) "
        "FROM (SELECT *, unnest(string_split(drug, ' / ')) AS name FROM medications) GROUP BY ALL ORDER BY ALL"
    ).fetchall():
        found[p]["drugs"][drug] = {"day": day, "age": age}
    for p, code, day, value in con.execute(
        "SELECT patient_id, code, date_diff('day', DATE '2000-01-01', observed_date), value_number "
        "FROM observations WHERE value_number IS NOT NULL ORDER BY ALL"
    ).fetchall():
        found[p]["labs"].setdefault(code, []).append([day, value])
    con.close()
    return list(found.values())


def _replaced(name: str, changes: list[tuple[str, str]]) -> str:
    """A file from the real page with some text swapped. Stops if the page no longer has that text."""
    text = (STATIC / name).read_text(encoding="utf-8")
    for old, new in changes:
        if text.count(old) != 1:
            raise SystemExit(f"{name} has changed: expected exactly one {old!r}")
        text = text.replace(old, new)
    return text


def build(out: Path, work: Path) -> Path:
    """Write the site to `out` and return the invented database behind it."""
    run_pipeline(invented_folder().write(work / "in"), work / "out", work / "key")
    database = work / "out" / DATABASE
    engine = QueryEngine(database)
    options = engine.options()
    engine.close()
    report = json.loads((work / "out" / "report.json").read_text(encoding="utf-8"))
    for rule in report["rules"]:
        rule["rows"] = rule["rows"] if rule["rows"] >= MIN_COUNT else None
    data = {
        "minCount": MIN_COUNT, "refusedSmall": REFUSED_SMALL, "refusedCombination": REFUSED_COMBINATION,
        "research": RESEARCH_QUESTION.model_dump(exclude_none=True), "options": options, "report": report,
        "badInputs": run_bad_inputs(), "patients": people(database),
    }

    out.mkdir(parents=True, exist_ok=True)
    (out / "demo-data.json").write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    page = _replaced("index.html", [
        ('<script type="module" src="/static/app.js">',
         '<script type="module" src="demo-api.js"></script>\n<script type="module" src="app.js">'),
        ("/static/style.css", "style.css"),
        ("<body>", f"<body>\n{NOTICE}"),
        # There is no server here, so the page must not claim to run anything.
        ("Sends invented bad files and unsafe questions through the real pipeline, in a temporary folder.",
         "Invented bad files and unsafe questions, sent through the real pipeline when this site was built."),
        ("Not run yet", "Recorded results"),
        ("Run the tests", "Show the results"),
    ])
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / "style.css").write_text((STATIC / "style.css").read_text(encoding="utf-8") + NOTICE_STYLE, encoding="utf-8")
    script = _replaced("app.js", [('"Run again"', '"Show again"')])
    (out / "app.js").write_text(script, encoding="utf-8")
    shutil.copy(ROOT / "site" / "demo-api.js", out)
    (out / ".nojekyll").touch()
    return database


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "_site")
    with tempfile.TemporaryDirectory(prefix="site-") as temp:
        build(target, Path(temp))
    print(f"Built {target}")
