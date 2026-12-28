# Design, limits and AI log

**Answer: 66 patients.** A separate script that shares no code with the pipeline gets the same number from the raw files.

## Design

Python loads the CSV files into an in-memory DuckDB database, so raw data is never written to disk. Every row is either kept or logged with its file, line and reason; the run fails if the totals do not add up.

| Problem in the data | Rows | Decision |
|---|---:|---|
| Fully repeated observations | 1,249 | Removed. Rows that differ in any column are kept, because one code can hold several findings |
| Protein labelled g/dL with g/L values; globulin the reverse | 25,546 | Corrected. A protein of 70 g/dL is impossible; 7.0 is normal |
| One unit written two ways | 14,699 | One spelling |
| ECG waveforms and images stored as text | 2,144 | Removed, because they cannot be checked for identifiers |
| Events dated after death | 2,222 | Kept and marked; most are causes of death |
| Stop date before start | 70 | Start kept, stop blanked |
| Creatinine above 20 mg/dL | 179 | Kept and marked suspect |

Blank stop dates mean "ongoing". No record had a blank result or an unknown patient; either would be rejected and logged. Dates and timestamps both become the calendar date as written. All 371,210 drug names are reduced to generic ingredients.

**Privacy.** IDs, names, addresses and ID numbers become keyed (HMAC) made-up IDs. Birth dates, places and spending are dropped, and ages stop at 90. Each patient's dates move back by one fixed amount. Ages are calculated first, because leap years could otherwise move someone across the 18-year limit. A final scan stops the run if an original identifier appears in the clean dataset.

**Several queries that together reveal one person.** Asking for a group, then the same group minus one person, exposes that person by subtraction. In production I would keep one shared history of released counts, refuse overlapping questions, limit questions per project, add small random noise, and have a person review unusual patterns.

**My own feature** is a first version of that defence. The idea came from this dataset: loosening one word of the research question gives a second allowed count, and the difference is fewer than 10 people. The API remembers who was in each released count and refuses a new group that differs by 1 to 9.

## Limits and what I left out

- The guard compares pairs. Three or more queries can still be combined, and a refusal itself gives a small hint.
- There are no user accounts, so the server only accepts connections from the same computer.
- The clean database still holds one row per event. It must stay behind the API.
- Unknown brand names are lower-cased and reported, not looked up. A full RxNorm lookup was left out to keep the pipeline offline.
- Unit ranges cover the tests that needed them. Other tests keep their most common unit.
- Names that are also ordinary words can cause a harmless row to be removed.

## AI log

**Used for:** Claude Code profiled the data, proposed the plan, and wrote the code, tests, web page and first draft of this page. I approved the plan before anything was built.

**What it got wrong, and the fix:**
- Its first duplicate check ignored the cost columns, so different prescriptions could have been called repeats. It now compares every column.
- Its guard could record a question it had refused as if it had been answered. A failing bad-input test exposed this.
- It expected the wrong result for an HbA1c conversion. The formula was right and the test was corrected.
- A blocked run could have updated the reject log but not the database. Both are now replaced only after the checks pass.

**What I changed or rejected:** I turned down a script-only demo and asked for a live one with a web page.
