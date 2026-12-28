import pytest
from fastapi.testclient import TestClient

from clinical_pipeline.api import create_app
from clinical_pipeline.badinputs import DIABETES, Folder
from clinical_pipeline.pipeline import run_pipeline
from clinical_pipeline.query import RESEARCH_QUESTION, CombinationGuard


@pytest.fixture(scope="module")
def out(tmp_path_factory):
    root = tmp_path_factory.mktemp("api")
    folder = Folder(25)
    for number in range(30):
        folder.bystander(number)
    for number in range(9):
        folder.add("conditions", START="2010-01-01", PATIENT=f"bystander-{number:04d}", CODE="nine", DESCRIPTION="Nine")
    for number in range(10):
        folder.add("conditions", START="2010-01-01", PATIENT=f"bystander-{number:04d}", CODE="ten", DESCRIPTION="Ten")
    for number in range(22):
        folder.add("conditions", START="2010-01-01", PATIENT=f"test-patient-{number:04d}", CODE="most", DESCRIPTION="Most")
    run_pipeline(folder.write(root / "in"), root / "out", root / "key")
    return root / "out"


@pytest.fixture
def client(out):
    (out / "released_queries.jsonl").unlink(missing_ok=True)
    return TestClient(create_app(out))


def ask(client, code):
    return client.post("/api/count", json={"diagnosis": {"code": code}}).json()


def test_limit_is_ten(client):
    assert ask(client, "ten")["count"] == 10
    assert ask(client, "nine")["status"] == "refused"


def test_nobody_and_a_few_get_the_same_reply(client):
    assert ask(client, "nine") == ask(client, "no-such-code")


def test_research_question(client):
    assert client.get("/api/research-question").json()["answer"]["count"] == 25


def test_subset_of_a_released_group_is_refused_even_after_restart(client, out):
    assert ask(client, DIABETES)["count"] == 25
    assert ask(client, "most")["status"] == "refused"  # 22 of the same 25 people
    assert ask(client, "ten")["count"] == 10
    restarted = TestClient(create_app(out))
    assert ask(restarted, "most")["status"] == "refused"
    assert ask(restarted, DIABETES)["count"] == 25  # repeating a question reveals nothing new


@pytest.mark.parametrize("body", [
    {}, {"patient_id": "P-1"}, {"diagnosis": {"code": "1", "patient_id": "P-1"}},
    {"lab": {"code": "4548-4", "operator": "> 0 OR 1=1 --", "value": 1}},
    {"lab": {"code": "4548-4", "operator": ">", "value": 1, "after_first_drug": True}},
])
def test_unknown_filters_are_errors(client, body):
    assert client.post("/api/count", json=body).status_code == 422


def test_not_a_number_is_an_error_not_a_crash(client):
    body = '{"lab": {"code": "4548-4", "operator": ">", "value": NaN}}'
    reply = client.post("/api/count", content=body, headers={"Content-Type": "application/json"})
    assert reply.status_code == 422


def test_sql_in_a_code_is_only_text(client):
    assert ask(client, "x' OR '1'='1")["status"] == "refused"


def test_options_list_only_shared_codes_and_no_ids(client):
    response = client.get("/api/options")
    codes = {d["code"] for d in response.json()["diagnoses"]}
    assert codes == {DIABETES, "ten", "most"}
    assert "P-" not in response.text


def test_guard():
    guard, people = CombinationGuard(), [str(n) for n in range(100)]
    guard.remember(frozenset(people[:50]))
    assert guard.allows(frozenset(people[:50]))
    assert guard.allows(frozenset(people[:40]))
    assert not guard.allows(frozenset(people[:41]))
    assert not guard.allows(frozenset(people[:59]))
    assert guard.allows(frozenset(people[50:]))
    assert RESEARCH_QUESTION.lab.after_first_drug
