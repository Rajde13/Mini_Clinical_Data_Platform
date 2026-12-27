"""The web page and the count-only API behind it."""
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .badinputs import run_bad_inputs
from .pipeline import DATABASE, REPORT
from .query import MIN_COUNT, RESEARCH_QUESTION, Answer, CountQuery, QueryEngine

STATIC = Path(__file__).parent / "static"
LEDGER = "released_queries.jsonl"


def create_app(out: Path) -> FastAPI:
    out = Path(out)
    engine = QueryEngine(out / DATABASE, out / LEDGER)
    app = FastAPI(title="Clinical counts", description="Counts of patients. Never individual records.")

    @app.post("/api/count")
    def count(query: CountQuery) -> Answer:
        return engine.count(query)

    @app.get("/api/research-question")
    def research_question() -> dict:
        return {"query": RESEARCH_QUESTION.model_dump(exclude_none=True), "answer": engine.count(RESEARCH_QUESTION)}

    @app.get("/api/options")
    def options() -> dict:
        return engine.options()

    @app.get("/api/report")
    def report() -> dict:
        """What the pipeline did. Small row counts are hidden here; report.json has them in full."""
        full = json.loads((out / REPORT).read_text(encoding="utf-8"))
        for rule in full["rules"]:
            if rule["rows"] < MIN_COUNT:
                rule["rows"] = None
        return full

    @app.post("/api/bad-inputs")
    def bad_inputs() -> list[dict]:
        """Runs invented bad data through the real pipeline in a temporary folder."""
        return run_bad_inputs()

    @app.get("/", include_in_schema=False)
    def page() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
