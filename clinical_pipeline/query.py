"""Count patients without showing anybody's records.

Three protections, in order:
1. Only the filters below exist. There is no free-form SQL and no patient filter.
2. Counts under MIN_COUNT are refused, zero included, always with the same words.
3. A new question is refused if comparing it with an earlier answer would isolate
   1 to 9 people (see CombinationGuard).
"""
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import duckdb
from pydantic import BaseModel, ConfigDict, Field, model_validator

MIN_COUNT = 10

REFUSED_SMALL = (
    "Refused: fewer than 10 patients match, and a small group could identify someone. "
    "This is also the reply when nobody matches."
)
REFUSED_COMBINATION = (
    "Refused: comparing this count with one already released would isolate fewer than 10 patients."
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # an unknown filter is an error, never ignored


class Diagnosis(_Strict):
    code: str = Field(max_length=40, description="SNOMED code. A diagnosis on any date counts.")


class Drug(_Strict):
    name: str = Field(max_length=120, description="Generic name, such as metformin. Combinations containing it count.")
    min_age_at_first: int | None = Field(None, ge=0, le=90, description="Youngest age on the first start date")


class Lab(_Strict):
    code: str = Field(max_length=40, description="LOINC code")
    operator: Literal[">", ">=", "<", "<="]
    value: float = Field(allow_inf_nan=False)
    after_first_drug: bool = Field(False, description="Only tests on a later day than the drug's first start date")


class CountQuery(_Strict):
    diagnosis: Diagnosis | None = None
    drug: Drug | None = None
    lab: Lab | None = None

    @model_validator(mode="after")
    def _complete(self):
        if not (self.diagnosis or self.drug or self.lab):
            raise ValueError("Choose at least one of diagnosis, drug or lab")
        if self.lab and self.lab.after_first_drug and not self.drug:
            raise ValueError("after_first_drug needs a drug")
        return self


class Answer(BaseModel):
    status: Literal["answered", "refused"]
    count: int | None = None
    message: str


# The brief's question. Codes only: the answer is always computed.
RESEARCH_QUESTION = CountQuery(
    diagnosis=Diagnosis(code="44054006"),
    drug=Drug(name="metformin", min_age_at_first=18),
    lab=Lab(code="4548-4", operator=">", value=5.7, after_first_drug=True),
)


class CombinationGuard:
    """Stops subtraction attacks: ask for 100 people, then 99 of them, and one is exposed.

    It remembers who was in each released count. A new group is refused if it sits inside
    (or around) a released group with 1 to 9 people between them, or if the two groups
    differ by only 1 to 9 people in total.
    """

    def __init__(self):
        self._released: list[frozenset[str]] = []

    def allows(self, group: frozenset[str]) -> bool:
        return not any(self._isolates(group, earlier) for earlier in self._released)

    def remember(self, group: frozenset[str]) -> None:
        if group not in self._released:
            self._released.append(group)

    @staticmethod
    def _isolates(a: frozenset[str], b: frozenset[str]) -> bool:
        # For nested groups the symmetric difference is exactly the gap between them.
        return 0 < len(a ^ b) < MIN_COUNT


class QueryEngine:
    """Answers CountQuery objects from the cleaned database.

    `ledger` is a file of released questions. It is replayed at start-up, so restarting
    the server does not make the guard forget.
    """

    def __init__(self, database: Path, ledger: Path | None = None):
        if not Path(database).is_file():
            raise FileNotFoundError(f"{database} not found. Run the pipeline first.")
        self._con = duckdb.connect(str(database), read_only=True)
        self._lock = threading.Lock()
        self._ledger = Path(ledger) if ledger else None
        self._guard = CombinationGuard()
        # The size of the whole dataset is public, so it counts as already released.
        everyone = self._con.execute("SELECT patient_id FROM patients").fetchall()
        self._guard.remember(frozenset(p for (p,) in everyone))
        # The approved study question goes first, so no other question can lock it out.
        self._replay(RESEARCH_QUESTION)
        if self._ledger and self._ledger.exists():
            for line in self._ledger.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    self._replay(CountQuery.model_validate(json.loads(line)["query"]))

    def close(self) -> None:
        self._con.close()

    def count(self, query: CountQuery) -> Answer:
        with self._lock:
            group = self._matching(query)
            if len(group) < MIN_COUNT:
                return Answer(status="refused", message=REFUSED_SMALL)
            if not self._guard.allows(group):
                return Answer(status="refused", message=REFUSED_COMBINATION)
            self._guard.remember(group)
            self._write_ledger(query)
            return Answer(status="answered", count=len(group), message=f"{len(group):,} patients match.")

    def options(self) -> dict:
        """Choices for the query form. Only codes and drugs shared by enough patients are listed."""
        with self._lock:
            def coded(kind, table, extra=""):
                rows = self._con.execute(
                    f"SELECT t.code, any_value(c.description), any_value(t.unit) FROM "
                    f"(SELECT code, patient_id, {'unit' if kind == 'lab' else 'NULL AS unit'} FROM {table} {extra}) t "
                    f"LEFT JOIN codes c ON c.kind = '{kind}' AND c.code = t.code "
                    "GROUP BY t.code HAVING count(DISTINCT t.patient_id) >= ? ORDER BY 2, 1", [MIN_COUNT]
                ).fetchall()
                return [{"code": c, "name": n or c, "unit": u} for c, n, u in rows]

            drugs = self._con.execute(
                "SELECT name FROM (SELECT patient_id, unnest(string_split(drug, ' / ')) AS name FROM medications) "
                "GROUP BY name HAVING count(DISTINCT patient_id) >= ? ORDER BY name", [MIN_COUNT]
            ).fetchall()
            return {
                "diagnoses": coded("diagnosis", "conditions"),
                "drugs": [d for (d,) in drugs],
                "labs": coded("lab", "observations", "WHERE value_number IS NOT NULL"),
            }

    def _replay(self, query: CountQuery) -> None:
        group = self._matching(query)
        if len(group) >= MIN_COUNT and self._guard.allows(group):
            self._guard.remember(group)

    def _matching(self, query: CountQuery) -> frozenset[str]:
        """Patient IDs matching every filter. They never leave this module."""
        steps, joins, params = [], [], []
        if query.drug:
            steps.append(
                "first_dose AS (SELECT patient_id, min(start_date) AS day, min(age_at_start) AS age "
                "FROM medications WHERE list_contains(string_split(drug, ' / '), ?) GROUP BY patient_id)"
            )
            params.append(query.drug.name.strip().lower())
            joins.append("JOIN first_dose f USING (patient_id)")
        where = []
        if query.drug and query.drug.min_age_at_first is not None:
            where.append("f.age >= ?")
            params.append(query.drug.min_age_at_first)
        if query.diagnosis:
            where.append("p.patient_id IN (SELECT patient_id FROM conditions WHERE code = ?)")
            params.append(query.diagnosis.code.strip())
        if query.lab:
            later = "AND o.observed_date > f.day" if query.lab.after_first_drug else ""
            where.append(
                "EXISTS (SELECT 1 FROM observations o WHERE o.patient_id = p.patient_id AND o.code = ? "
                f"AND o.value_number {query.lab.operator} ? {later})"  # operator is one of four fixed strings
            )
            params += [query.lab.code.strip(), query.lab.value]
        sql = (f"WITH {', '.join(steps)} " if steps else "") + f"SELECT p.patient_id FROM patients p {' '.join(joins)}"
        if where:
            sql += f" WHERE {' AND '.join(where)}"
        return frozenset(p for (p,) in self._con.execute(sql, params).fetchall())

    def _write_ledger(self, query: CountQuery) -> None:
        if self._ledger:
            entry = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "query": query.model_dump(exclude_none=True)}
            with open(self._ledger, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
