"""The written rules must count correctly and never invent an approval."""

from app.services.synthesis import build


def trial(phase="Phase 1", sponsor="A", status="COMPLETED", start="2020-01"):
    return {"phase": phase, "sponsor": sponsor, "status": status, "start_date": start}


def run(trials, regulatory=None):
    return build("drug", "drug", trials, 500, regulatory, [], ["test"], False, False)


def test_counts():
    out = run([trial("Phase 3"), trial("Phase 4", "B"), trial(status="RECRUITING")])
    assert out["summary"]["total_trials"] == 500
    assert out["summary"]["tracked_trials"] == 3
    assert out["summary"]["late_stage_trials"] == 2
    assert out["summary"]["active_trials"] == 1
    assert out["sponsors"][0] == {"name": "A", "trials": 2, "share": 66.7}


def test_timeline_has_no_gaps():
    out = run([trial(start="2018-05"), trial(start="2021-01"), trial(start=None)])
    assert [(y["year"], y["starts"]) for y in out["timeline"]] == [(2018, 1), (2019, 0), (2020, 0), (2021, 1)]


def test_no_trials_does_not_crash():
    out = run([])
    assert out["summary"]["tracked_trials"] == 0
    assert out["summary"]["approved"] is False
