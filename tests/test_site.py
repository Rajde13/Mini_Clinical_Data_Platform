"""The demo site counts in the browser. It must give exactly the replies the real engine gives."""
import json
import random
import shutil
import subprocess

import pytest

from build_site import ROOT, build
from clinical_pipeline.query import CountQuery, QueryEngine

RUN = """
import { readFileSync } from "node:fs";
const [engine, data, queries] = process.argv.slice(1);
const { DemoEngine } = await import(engine);
const read = (path) => JSON.parse(readFileSync(path, "utf8"));
const demo = new DemoEngine(read(data));
console.log(JSON.stringify(read(queries).map((query) => demo.count(query))));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_browser_and_server_give_the_same_replies(tmp_path):
    database = build(tmp_path / "site", tmp_path)
    data = json.loads((tmp_path / "site" / "demo-data.json").read_text(encoding="utf-8"))
    rng, queries = random.Random(1), []
    while len(queries) < 400:
        query = {}
        if rng.random() < .5:
            query["diagnosis"] = {"code": rng.choice(data["options"]["diagnoses"])["code"]}
        if rng.random() < .6:
            query["drug"] = {"name": rng.choice(data["options"]["drugs"])}
            if rng.random() < .5:
                query["drug"]["min_age_at_first"] = rng.randrange(18, 80)
        if rng.random() < .6:
            code = rng.choice(data["options"]["labs"])["code"]
            values = [v for p in data["patients"] for _, v in p["labs"].get(code, [])]
            query["lab"] = {"code": code, "operator": rng.choice([">", ">=", "<", "<="]), "value": rng.choice(values),
                            "after_first_drug": "drug" in query and rng.random() < .5}
        if query:
            queries.append(query)

    engine = QueryEngine(database)
    expected = [engine.count(CountQuery.model_validate(q)).model_dump() for q in queries]
    engine.close()
    (tmp_path / "queries.json").write_text(json.dumps(queries), encoding="utf-8")
    reply = subprocess.run(
        ["node", "--input-type=module", "-e", RUN, (ROOT / "site" / "demo-api.js").as_uri(),
         str(tmp_path / "site" / "demo-data.json"), str(tmp_path / "queries.json")],
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    assert json.loads(reply.stdout) == expected
    replies = {e["message"] for e in expected if e["status"] == "refused"}
    assert len(replies) == 2 and any(e["status"] == "answered" for e in expected)  # every kind was tried
