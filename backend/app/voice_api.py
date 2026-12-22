"""Voice line: the webhook Vapi calls, the call log, and the dashboard behind the Voice tab.

The log keeps tool results, timings, the outcome and the truth check. It keeps no audio and
no transcript; the only spoken words stored are the few around a number that failed the check.
"""
from __future__ import annotations

import hmac
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, ValidationError

from .services import voice_tools as vt

router = APIRouter(prefix="/api/voice", tags=["voice"])
MAX_ATTEMPTS = 2       # drug-name tries before the agent must stop guessing
_outage = {"on": False}

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  id TEXT PRIMARY KEY, seen_at REAL NOT NULL, ended_reason TEXT, seconds REAL, truth TEXT);
CREATE TABLE IF NOT EXISTS tools (
  call_id TEXT NOT NULL, tool_id TEXT NOT NULL, name TEXT NOT NULL, ok INTEGER NOT NULL,
  ms INTEGER NOT NULL, detail TEXT NOT NULL, text TEXT NOT NULL, at REAL NOT NULL,
  PRIMARY KEY (call_id, tool_id));
"""


def _db() -> sqlite3.Connection:
    path = os.getenv("VOICE_DB") or os.path.join(os.path.dirname(__file__), "..", "voice.db")
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


# ── access ───────────────────────────────────────────────────────────────────

def vapi_only(authorization: str = Header("")) -> None:
    token = os.getenv("VOICE_WEBHOOK_TOKEN", "")
    if not token:
        raise HTTPException(503, "VOICE_WEBHOOK_TOKEN is not set")
    if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Bad token")


def local_only(request: Request) -> None:
    """The tunnel exposes this server; the call log is for this machine.

    shortcut: relies on the tunnel adding X-Forwarded-For. Add a login before hosting it.
    """
    host = request.client.host if request.client else ""
    if "x-forwarded-for" in request.headers or host not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(403, "Local dashboard only")


# ── webhook ──────────────────────────────────────────────────────────────────

class _Function(BaseModel):
    name: str
    arguments: Any = None


class _ToolCall(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    function: _Function


class _Call(BaseModel):
    id: str = Field(min_length=1, max_length=200)


class _Turn(BaseModel):
    role: str = ""
    message: Optional[str] = None


class _Artifact(BaseModel):
    messages: list[_Turn] = Field(default_factory=list)


class _Message(BaseModel):
    type: str
    call: Optional[_Call] = None
    toolCallList: list[_ToolCall] = Field(default_factory=list)
    endedReason: Optional[str] = None
    startedAt: Optional[datetime] = None
    endedAt: Optional[datetime] = None
    artifact: _Artifact = Field(default_factory=_Artifact)


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(headers={"User-Agent": "PharmaScope/2.0"})


def _rows(call_id: str) -> list[sqlite3.Row]:
    with closing(_db()) as db:
        return db.execute("SELECT * FROM tools WHERE call_id=? ORDER BY at", (call_id,)).fetchall()


def _save_tool(*row: Any) -> None:
    with closing(_db()) as db, db:
        db.execute("INSERT OR IGNORE INTO calls (id, seen_at) VALUES (?,?)", (row[0], time.time()))
        db.execute("INSERT OR IGNORE INTO tools VALUES (?,?,?,?,?,?,?,?)", (*row, time.time()))


async def _run(name: str, args: dict, history: list[sqlite3.Row]) -> tuple[str, str]:
    """Return (detail for the log, line for the agent). The rules here do not trust the LLM."""
    if name == "hand_to_human":
        reason = args.get("reason")
        if reason not in vt.HANDOFF_REASONS:
            raise vt.ToolError("Unknown reason. Use one of: " + ", ".join(vt.HANDOFF_REASONS))
        return reason, (f"Request logged. {vt.HANDOFF_REASONS[reason]} Say this is a "
                        "demonstration line and nobody will call back. Then end the call.")
    if name not in ("resolve_drug", "find_trials"):
        raise vt.ToolError("Unknown tool.")
    if _outage["on"]:
        raise vt.ToolError("The source did not respond. Say you cannot reach it right now, do "
                           "not guess, and offer to log a request with reason system_down.")
    async with _http() as client:
        if name == "resolve_drug":
            last_search = max((i for i, r in enumerate(history)
                               if r["name"] == "find_trials" and r["ok"]), default=-1)
            tries = sum(r["name"] == "resolve_drug" for r in history[last_search + 1:])
            if tries >= MAX_ATTEMPTS:
                raise vt.ToolError("Two attempts already failed. Stop guessing and call "
                                   "hand_to_human with reason not_understood.")
            return await vt.resolve_drug(client, args.get("heard"))
        drug = str(args.get("drug") or "").strip().lower()
        if drug not in {r["detail"] for r in history if r["name"] == "resolve_drug" and r["ok"]}:
            raise vt.ToolError("That name was not checked in this call. Use resolve_drug first, "
                               "read the name back, and search after the caller says yes.")
        place = args.get("place")
        return f"{drug} / {place or 'any place'}"[:120], await vt.find_trials(client, drug, place)


async def _tool(call_id: str, tc: _ToolCall) -> dict:
    history = await run_in_threadpool(_rows, call_id)
    done = next((r for r in history if r["tool_id"] == tc.id), None)
    if done is None:
        start = time.perf_counter()
        try:
            args = tc.function.arguments
            if isinstance(args, str):
                args = json.loads(args or "{}")
            if not isinstance(args, dict):
                raise ValueError
            detail, text = await _run(tc.function.name, args, history)
            ok = True
        except ValueError:
            ok, detail, text = False, "bad arguments", "The request was malformed. Ask the caller again."
        except vt.ToolError as exc:
            ok, detail, text = False, "refused or failed", str(exc)
        except Exception:  # a crash here would leave the caller in silence
            ok, detail, text = False, "internal error", "Something failed. Say so and offer to log a request."
        ms = int((time.perf_counter() - start) * 1000)
        text = " ".join(text.split())  # Vapi needs one flat line
        await run_in_threadpool(_save_tool, call_id, tc.id, tc.function.name[:60], int(ok), ms, detail, text)
    else:  # a retried webhook gets the first answer, not a second ticket
        ok, text = bool(done["ok"]), done["text"]
    return {"toolCallId": tc.id, "result" if ok else "error": text}


def _finish(call_id: str, m: _Message) -> None:
    results = [r["text"] for r in _rows(call_id) if r["ok"]]
    spoken = [t.message for t in m.artifact.messages if t.role in ("bot", "assistant") and t.message]
    truth = vt.truth_check(spoken, results) if spoken else None
    secs = (m.endedAt - m.startedAt).total_seconds() if m.startedAt and m.endedAt else None
    with closing(_db()) as db, db:
        db.execute(
            "INSERT INTO calls (id, seen_at, ended_reason, seconds, truth) VALUES (?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET ended_reason=excluded.ended_reason, "
            "seconds=excluded.seconds, truth=excluded.truth",
            (call_id, time.time(), m.endedReason or "unknown", secs, json.dumps(truth)))


@router.post("/webhook", dependencies=[Depends(vapi_only)])
async def webhook(request: Request) -> dict:
    try:
        m = _Message.model_validate((await request.json())["message"])
    except (ValueError, KeyError, TypeError, ValidationError):
        raise HTTPException(422, "Not a Vapi message")
    if m.type == "tool-calls":
        if m.call is None:
            raise HTTPException(422, "Missing call id")
        # In order: a later tool in the same request may depend on an earlier one.
        return {"results": [await _tool(m.call.id, tc) for tc in m.toolCallList]}
    if m.type == "end-of-call-report" and m.call is not None:
        await run_in_threadpool(_finish, m.call.id, m)
    return {}


# ── dashboard ────────────────────────────────────────────────────────────────

def outcome(tools: list[dict], ended: bool) -> str:
    handoffs = {t["detail"] for t in tools if t["name"] == "hand_to_human" and t["ok"]}
    if handoffs & vt.SAFETY_REASONS:
        return "safety handoff"
    if handoffs:
        return "handoff"
    if not ended:
        return "in progress"
    return "contained" if any(t["name"] == "find_trials" and t["ok"] for t in tools) else "incomplete"


@router.get("/dashboard", dependencies=[Depends(local_only)])
def dashboard() -> dict:
    with closing(_db()) as db:
        rows = db.execute("SELECT * FROM calls ORDER BY seen_at DESC").fetchall()
        tools: dict[str, list[dict]] = {}
        for r in db.execute("SELECT call_id, name, ok, ms, detail, text FROM tools ORDER BY at"):
            tools.setdefault(r["call_id"], []).append(
                {"name": r["name"], "ok": bool(r["ok"]), "ms": r["ms"], "detail": r["detail"], "text": r["text"]})
    calls = [{"id": r["id"], "ended_reason": r["ended_reason"], "seconds": r["seconds"],
              "truth": json.loads(r["truth"]) if r["truth"] else None, "tools": tools.get(r["id"], []),
              "outcome": outcome(tools.get(r["id"], []), r["ended_reason"] is not None)} for r in rows]
    ended = [c for c in calls if c["ended_reason"] is not None]
    # A side-effect call should reach a human, so it is not a containment failure.
    scope = [c for c in ended if c["outcome"] != "safety handoff"]
    times = [c["seconds"] for c in ended if c["seconds"] is not None]
    checks = [c["truth"] for c in ended if c["truth"]]
    used = [t for c in calls for t in c["tools"]]
    return {
        "outage": _outage["on"],
        "metrics": {
            "calls": len(ended),
            "contained": sum(c["outcome"] == "contained" for c in scope), "containable": len(scope),
            "safety_handoffs": len(ended) - len(scope),
            "avg_seconds": round(sum(times) / len(times), 1) if times else None,
            "tool_errors": sum(not t["ok"] for t in used), "tool_calls": len(used),
            "numbers_checked": sum(t["checked"] for t in checks),
            "numbers_matched": sum(t["matched"] for t in checks),
        },
        "calls": calls[:20],
    }


class Outage(BaseModel):
    on: bool


@router.put("/outage", dependencies=[Depends(local_only)])
def set_outage(body: Outage) -> dict:
    """Demo switch: the tools behave as if every source is down."""
    _outage["on"] = body.on
    return {"outage": body.on}
