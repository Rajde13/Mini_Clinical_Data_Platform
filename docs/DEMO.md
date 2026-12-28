# Live demo, about 5 minutes

**Before you start:** stop any running server and delete `output\released_queries.jsonl` if it exists.

1. **Run the pipeline** (about 15 seconds).
   ```powershell
   .venv\Scripts\python -m clinical_pipeline run --data data
   ```
   Point out: rows read equal rows kept plus rows left out, and the answer is 66.

2. **Check it independently.**
   ```powershell
   .venv\Scripts\python scripts\verify_answer.py data
   ```
   Same answer from the raw files, with none of the pipeline's code.

3. **Open the web page.**
   ```powershell
   .venv\Scripts\python -m clinical_pipeline serve
   ```
   Go to http://127.0.0.1:8000. It opens on the research question and its answer: 66 of 3,539 patients. Each dot is one patient; blue shows how many match, not which ones.

4. **Try to expose someone.** Change "On a later day than the first dose" to "On any date" and press **Count patients**. It is refused, because subtracting the two answers would isolate fewer than 10 people.

5. **Ask for a small group.** Press **Reset**, set the lab value to 9 and count. It is refused, with the same words used when nobody matches.

6. **Show the cleaning report.** Open **Cleaning log**. The best story is protein: 12,773 results were labelled g/dL but held g/L values.

7. **Break it.** Open **Bad-input tests** and press **Run the tests**. All 11 are handled; talk through the wrong unit, 30 February, the unknown patient and the two-query attack.

If the page fails, `python -m clinical_pipeline bad-inputs` shows the same tests in the terminal.
