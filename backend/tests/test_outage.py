"""An openFDA outage must read as unknown, and a disease search is not white space."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.services import synthesis

TRIAL = {"nct_id": "N1", "title": "t", "phase": "Phase 3", "status": "RECRUITING", "sponsor": "S",
         "enrollment": 1, "start_date": "2024-01", "conditions": []}


@pytest.fixture
def api(monkeypatch):
    saved = []

    async def trials(client, q):
        return [TRIAL], 1
    monkeypatch.setattr(main.clinicaltrials, "fetch", trials)
    monkeypatch.setattr(main, "cache_read", lambda *a, **k: None)
    monkeypatch.setattr(main, "cache_write", lambda k, v: saved.append(k))

    def run(status, q="semaglutide"):
        real = httpx.AsyncClient
        monkeypatch.setattr(main.httpx, "AsyncClient", lambda **k: real(
            transport=httpx.MockTransport(lambda r: httpx.Response(status))))
        return TestClient(main.app).get("/api/intelligence", params={"q": q}).json(), saved
    return run


def test_openfda_down_is_unknown_and_not_cached(api):
    body, saved = api(503)
    assert body["meta"]["unavailable"] == ["openFDA label", "openFDA safety"]
    assert body["summary"]["tracked_trials"] == 1 and not saved
    assert not any("label matched" in o for o in body["brief"]["opportunities"])
    assert any("unknown" in i for i in body["brief"]["insights"])


def test_openfda_404_is_an_answer(api):
    body, saved = api(404)
    assert body["meta"]["unavailable"] == [] and saved
    assert any("as a drug name" in o for o in body["brief"]["opportunities"])


def test_a_disease_is_never_called_white_space():
    b = synthesis.build("obesity", "indication", [TRIAL], 1, None, [], [], False, False)["brief"]
    assert not any("white" in o.lower() for o in b["opportunities"])
