"""Second opinion on the research question, straight from the raw files.

Shares no code with the pipeline and uses only the standard library, so a bug in one
is unlikely to be repeated in the other. Usage: python scripts/verify_answer.py <folder>
"""
import csv
import sys
from pathlib import Path


def rows(folder, name):
    with open(Path(folder) / f"{name}.csv", encoding="utf-8-sig", newline="") as handle:
        yield from csv.DictReader(handle)


def answer(folder):
    born = {r["Id"]: r["BIRTHDATE"] for r in rows(folder, "patients")}
    diabetic = {r["PATIENT"] for r in rows(folder, "conditions") if r["CODE"] == "44054006"}
    first = {}
    for r in rows(folder, "medications"):
        if "metformin" in r["DESCRIPTION"].lower():
            day = r["START"][:10]
            first[r["PATIENT"]] = min(day, first.get(r["PATIENT"], day))

    def adult(patient):
        birth, day = born[patient], first[patient]
        return f"{int(birth[:4]) + 18}{birth[4:]}" <= day

    eligible = {p for p in first if p in diabetic and p in born and adult(p)}
    return len({
        r["PATIENT"] for r in rows(folder, "observations")
        if r["CODE"] == "4548-4" and r["PATIENT"] in eligible
        and r["DATE"][:10] > first[r["PATIENT"]] and float(r["VALUE"]) > 5.7
    })


if __name__ == "__main__":
    print(answer(sys.argv[1]))
