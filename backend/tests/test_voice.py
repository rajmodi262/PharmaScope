"""The voice webhook end to end, with ClinicalTrials.gov and RxNorm faked at the HTTP layer."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import voice_api
from app.main import app
from app.services import voice_tools as vt

AUTH = {"Authorization": "Bearer test-token"}
STUDY = {"protocolSection": {
    "identificationModule": {"briefTitle": "Weight study"}, "designModule": {"phases": ["PHASE3"]},
    "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Novo Nordisk"}}}}


class Upstream:
    def __init__(self):
        self.down, self.total, self.requests = False, 7, []
        self.names = {"some a glue tide": ["sometribove"], "someagluetide": ["Semaglutide"],
                      "semaglutide": ["semaglutide"], "pembro lizzy mab": ["Mab-425"],
                      "pembrolizzymab": ["pembrolizumab"]}

    def __call__(self, req):
        self.requests.append(req)
        if self.down:
            return httpx.Response(503)
        if "rxnav" in req.url.host:
            names = self.names.get(req.url.params["term"], [])
            return httpx.Response(200, json={"approximateGroup": {"candidate": [{"name": n} for n in names]}})
        return httpx.Response(200, json={"totalCount": self.total, "studies": [STUDY] if self.total else []})


@pytest.fixture
def up(monkeypatch, tmp_path):
    u = Upstream()
    monkeypatch.setenv("VOICE_WEBHOOK_TOKEN", "test-token")
    monkeypatch.setenv("VOICE_DB", str(tmp_path / "v.db"))
    monkeypatch.setattr(voice_api, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(u)))
    monkeypatch.setitem(voice_api._outage, "on", False)
    return u


client = TestClient(app)


def tool(name, args, tid, call="c1"):
    body = {"message": {"type": "tool-calls", "call": {"id": call},
                        "toolCallList": [{"id": tid, "type": "function", "function": {"name": name, "arguments": args}}]}}
    r = client.post("/api/voice/webhook", json=body, headers=AUTH)
    assert r.status_code == 200
    [res] = r.json()["results"]
    assert res["toolCallId"] == tid and ("result" in res) != ("error" in res)
    assert "\n" not in (res.get("result") or res.get("error"))
    return res


def end(*spoken, call="c1"):
    r = client.post("/api/voice/webhook", headers=AUTH, json={"message": {
        "type": "end-of-call-report", "call": {"id": call}, "endedReason": "customer-ended-call",
        "startedAt": "2026-12-03T10:00:00.000Z", "endedAt": "2026-12-03T10:01:30.000Z",
        "artifact": {"messages": [{"role": "bot", "message": s} for s in spoken] + [{"role": "user", "message": "99 trials"}]}}})
    assert r.status_code == 200


def latest():
    return client.get("/api/voice/dashboard").json()["calls"][0]


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "test-token"}])
def test_bad_token_is_refused(up, headers):
    assert client.post("/api/voice/webhook", json={}, headers=headers).status_code == 401


def test_missing_server_token_refuses_everyone(up, monkeypatch):
    monkeypatch.delenv("VOICE_WEBHOOK_TOKEN")
    assert client.post("/api/voice/webhook", json={}, headers={"Authorization": "Bearer "}).status_code == 503


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"message": 4}', b'{"message": {"type": "tool-calls"}}'])
def test_bad_body_is_refused(up, body):
    assert client.post("/api/voice/webhook", content=body, headers=AUTH).status_code == 422


@pytest.mark.parametrize("heard,want", [("some a glue tide", "semaglutide"), ("pembro lizzy mab", "pembrolizumab")])
def test_misheard_name_is_found_and_must_be_read_back(up, heard, want):
    text = tool("resolve_drug", {"heard": heard}, "t1")["result"]
    assert want in text and "clear yes" in text


def test_search_needs_a_name_checked_in_the_same_call(up):
    tool("resolve_drug", {"heard": "semaglutide"}, "t1", call="other")
    assert "resolve_drug first" in tool("find_trials", {"drug": "semaglutide"}, "t2")["error"]


def test_happy_call(up):
    tool("resolve_drug", {"heard": "semaglutide"}, "t1")
    text = tool("find_trials", json.dumps({"drug": "Semaglutide", "place": 'India" OR "x'}), "t2")["result"]
    assert text.startswith("7 recruiting trials for semaglutide")
    sent = up.requests[-1].url.params["filter.advanced"]
    assert sent == 'SEARCH[Location]("India OR x" AND AREA[LocationStatus]RECRUITING)'  # cannot leave the quotes
    end("There are seven recruiting trials. The first is in phase three.")
    c = latest()
    assert c["outcome"] == "contained" and c["seconds"] == 90
    assert c["truth"] == {"checked": 2, "matched": 2, "misses": []}


def test_no_trials_is_not_an_error_and_is_worded_carefully(up):
    up.total = 0
    tool("resolve_drug", {"heard": "semaglutide"}, "t1")
    assert "never say none exist" in tool("find_trials", {"drug": "semaglutide"}, "t2")["result"]
    end("No recruiting trials are listed on ClinicalTrials.gov.")
    assert latest()["truth"]["matched"] == 1


def test_invented_number_is_caught(up):
    tool("resolve_drug", {"heard": "semaglutide"}, "t1")
    tool("find_trials", {"drug": "semaglutide"}, "t2")
    end("There are twelve recruiting trials.")
    t = latest()["truth"]
    assert t["matched"] == 0 and "twelve" in t["misses"][0]


def test_outage_gives_an_error_to_speak_not_a_guess(up):
    tool("resolve_drug", {"heard": "semaglutide"}, "t1")
    up.down = True
    assert "do not guess" in tool("find_trials", {"drug": "semaglutide"}, "t2")["error"]
    end("No recruiting trials are listed.")       # the lie an outage invites
    c = latest()
    assert c["outcome"] == "incomplete" and c["truth"]["matched"] == 0


def test_demo_outage_switch(up):
    assert client.put("/api/voice/outage", json={"on": True}).json() == {"outage": True}
    assert "error" in tool("resolve_drug", {"heard": "semaglutide"}, "t1")
    assert not up.requests
    assert "result" in tool("hand_to_human", {"reason": "system_down"}, "t2")  # handoff still works


def test_third_attempt_is_refused(up):
    for i in range(2):
        tool("resolve_drug", {"heard": "zzqxv"}, f"t{i}")
    assert "not_understood" in tool("resolve_drug", {"heard": "semaglutide"}, "t9")["error"]


def test_side_effect_call_is_a_safety_handoff_not_a_failure(up):
    assert "doctor" in tool("hand_to_human", {"reason": "side_effect"}, "t1")["result"]
    end("Please contact a doctor now.")
    m = client.get("/api/voice/dashboard").json()["metrics"]
    assert m["safety_handoffs"] == 1 and m["containable"] == 0


def test_repeated_webhook_runs_once(up):
    first = tool("hand_to_human", {"reason": "caller_asked"}, "t1")
    assert tool("hand_to_human", {"reason": "caller_asked"}, "t1") == first
    assert len(latest()["tools"]) == 1
    end("Bye."), end("Bye.")
    assert client.get("/api/voice/dashboard").json()["metrics"]["calls"] == 1


@pytest.mark.parametrize("name,args", [("drop_tables", {}), ("hand_to_human", {"reason": "x"}), ("resolve_drug", "{bad"), ("resolve_drug", [1]), ("resolve_drug", None)])
def test_bad_tool_input_still_answers(up, name, args):
    assert "error" in tool(name, args, "t1")


def test_dashboard_is_not_served_through_a_tunnel(up):
    via = {"X-Forwarded-For": "203.0.113.9"}
    assert client.get("/api/voice/dashboard", headers=via).status_code == 403
    assert client.put("/api/voice/outage", json={"on": True}, headers=via).status_code == 403


@pytest.mark.parametrize("said,ok", [
    ("One moment, let me check.", True), ("Want the next one?", True),
    ("There are 446 trials.", True), ("There are four hundred and forty six trials.", True),
    ("There are forty-six trials.", False), ("There are three trials.", False), ("It is in phase two and phase three.", True),
    ("There are no more trials.", True), ("There are no trials.", False), ("I found one trial.", False)])
def test_truth_check_wording(said, ok):
    r = vt.truth_check([said], ["446 recruiting trials for x listed. A study, phase 2 and 3, run by Y"])
    assert (not r["misses"]) is ok, r
