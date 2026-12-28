# Mini clinical data platform

Turns four raw patient files into one clean, private dataset that answers questions with counts, never records.

**[Try the online demo](https://rajde13.github.io/Mini_Clinical_Data_Platform/).** It uses invented patients, so its numbers are not the challenge answer.

## Set up

Needs Python 3.12. From this folder, in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

On macOS or Linux, use `.venv/bin/python` instead of `.venv\Scripts\python`.

## Run

Put `patients.csv`, `conditions.csv`, `medications.csv` and `observations.csv` in any folder, then:

```powershell
.venv\Scripts\python -m clinical_pipeline run --data path\to\folder
```

This cleans the data, checks it for leaked identifiers and prints the answer to the research question. The full dataset takes about 15 seconds.

| Command | What it does |
|---|---|
| `python -m clinical_pipeline run --data <folder> [--out <folder>]` | Run the pipeline |
| `python -m clinical_pipeline serve` | Open the web page at http://127.0.0.1:8000 (API docs at `/docs`) |
| `python -m clinical_pipeline bad-inputs` | Send bad data and unsafe queries, and show each response |
| `python scripts/verify_answer.py <folder>` | Recount the answer from the raw files, sharing no code with the pipeline |
| `python -m pytest` | Run the automated tests |
| `python scripts/build_site.py` | Build the online demo in `_site/` from invented patients |

Stop the web server before running the pipeline again.

## What a run writes to `output/`

| File | Contents |
|---|---|
| `clinical.duckdb` | The clean dataset. Researchers should reach it only through the API |
| `rejected_rows.csv` | File, line number and reason for every row left out. No raw values |
| `report.json` | Rows read, kept and left out, and rows touched by each rule |
| `released_queries.jsonl` | Questions already answered, used by the combination guard. Delete it to start afresh |

The secret key behind the made-up IDs is created in `.secrets/pseudonym.key` on the first run. Keep it private, and keep it if you want the same IDs next time. Git ignores the key, the data and the output.

## Where things are

| File | Job |
|---|---|
| `clinical_pipeline/rules.py` | Every rule, its explanation and the lab units |
| `clinical_pipeline/ingest.py` | Read the CSV files |
| `clinical_pipeline/normalize.py` | Dates, repeats, blanks, units, unknown patients |
| `clinical_pipeline/drugs.py` | Generic drug names |
| `clinical_pipeline/privacy.py` | Made-up IDs, date shifts, identifier scanner |
| `clinical_pipeline/pipeline.py` | The whole run and its final checks |
| `clinical_pipeline/query.py` | Counts, the limit of 10, the combination guard |
| `clinical_pipeline/api.py`, `static/` | API and web page |
| `clinical_pipeline/badinputs.py` | The bad inputs |
| `scripts/build_site.py`, `site/` | The online demo, which counts in the browser because GitHub Pages cannot run Python |

See [WRITEUP.md](docs/WRITEUP.md) for the design and AI log, and [DEMO.md](docs/DEMO.md) for the live demo.
