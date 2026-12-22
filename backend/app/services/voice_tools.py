"""What the voice agent can do, and the check of what it said. No web framework, no storage.

Every tool returns one short line made to be spoken. A ToolError is a message for the
agent to act on; it is never a reason to guess.
"""
from __future__ import annotations

import asyncio
import re
from difflib import SequenceMatcher
from typing import Iterable, List, Optional, Tuple

import httpx

TRIALS = "https://clinicaltrials.gov/api/v2/studies"
RXNORM = "https://rxnav.nlm.nih.gov/REST/approximateTerm.json"
TIMEOUT = 4.0          # a caller is waiting in silence
MIN_SIMILARITY = 0.75
HANDOFF_REASONS = {
    "side_effect": "Tell the caller to contact a doctor now, or emergency services if it is urgent.",
    "medical_advice": "Tell the caller that a doctor or pharmacist must answer this.",
    "not_understood": "Apologise for not understanding.",
    "system_down": "Say the trial registry cannot be reached right now.",
    "caller_asked": "Confirm that the request is logged.",
}
SAFETY_REASONS = {"side_effect", "medical_advice"}


class ToolError(Exception):
    """The tool could not answer. The text tells the agent what to do next."""


async def _get(client: httpx.AsyncClient, url: str, params: dict) -> dict:
    """One quick retry, then give up honestly."""
    for attempt in range(2):
        try:
            r = await client.get(url, params=params, timeout=TIMEOUT)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError):
            if attempt:
                raise ToolError(
                    "The source did not respond. Say you cannot reach it right now, do not "
                    "guess, and offer to log a request with reason system_down.")
    raise AssertionError("unreachable")


def _clean(text: object) -> str:
    """Letters, digits, spaces and hyphens only: the value goes inside a search expression."""
    return " ".join(re.sub(r"[^\w\s-]", " ", str(text or ""), flags=re.UNICODE).split())[:80]


def best_match(heard: str, names: Iterable[str]) -> Optional[str]:
    """The name that looks most like what was heard, ignoring spaces.

    RxNorm's own score is not used: it ranked "Mab-425" (8.9) for "pembro lizzy mab" above
    the 8.3 it gave pembrolizumab once the spaces were removed.
    """
    joined = heard.lower().replace(" ", "")
    scored = [(SequenceMatcher(None, joined, n.lower().replace(" ", "")).ratio(), n) for n in names]
    if not scored:
        return None
    score, name = max(scored)
    return name if score >= MIN_SIMILARITY else None


async def resolve_drug(client: httpx.AsyncClient, heard: object) -> Tuple[str, str]:
    """Return (drug name, line for the agent)."""
    h = _clean(heard)
    if len(h) < 3:
        raise ToolError("No drug name was heard. Ask the caller to say it again slowly.")
    terms = {h, h.replace(" ", "")}
    pages = await asyncio.gather(*(_get(client, RXNORM, {"term": t, "maxEntries": "8"}) for t in terms))
    names = {c["name"].lower() for p in pages
             for c in (p.get("approximateGroup") or {}).get("candidate") or [] if c.get("name")}
    name = best_match(h, names)
    if name is None:
        raise ToolError("No close drug name found. Ask the caller to say it again or spell it.")
    spelled = " ".join(name.replace(" ", "")[:5].upper())
    return name, (f"Possible match: {name}. Ask: did you say {name}, starting {spelled}? "
                  "Search only after a clear yes.")


async def find_trials(client: httpx.AsyncClient, drug: str, place: object = None) -> str:
    """Recruiting trials. With a place, at least one site there must itself be recruiting."""
    where = _clean(place)
    params = {
        "query.intr": f'"{_clean(drug)}"', "filter.overallStatus": "RECRUITING",
        "countTotal": "true", "pageSize": "3", "sort": "LastUpdatePostDate:desc",
        "fields": "NCTId|BriefTitle|Phase|LeadSponsorName",
    }
    if where:
        params["filter.advanced"] = f'SEARCH[Location]("{where}" AND AREA[LocationStatus]RECRUITING)'
    data = await _get(client, TRIALS, params)
    total = int(data.get("totalCount", 0))
    scope = f" with a recruiting site in {where}" if where else ""
    head = f"{total} recruiting trials for {drug}{scope} listed on ClinicalTrials.gov."
    if not total:
        return (f"{head} Say none are listed on ClinicalTrials.gov; never say none exist. "
                "Other registries are not searched.")
    out = []
    for s in data.get("studies", []):
        ps = s.get("protocolSection", {})
        phases = (ps.get("designModule") or {}).get("phases") or []
        digits = [p[-1] for p in phases if p[-1].isdigit()]
        phase = f", phase {' and '.join(digits)}" if digits else ""
        out.append(f"{ps['identificationModule'].get('briefTitle', 'Untitled study')}{phase}, "
                   f"run by {ps['sponsorCollaboratorsModule']['leadSponsor']['name']}")
    return (f"{head} Most recently updated: " + "; then: ".join(out)
            + ". Say the count and only the first title, then ask if they want the next.")


# ── the truth check ──────────────────────────────────────────────────────────

_UNITS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
          "fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_VALUE = {w: i for i, w in enumerate(_UNITS)} | {w: (i + 2) * 10 for i, w in enumerate(_TENS)}
_SCALE = {"hundred": 100, "thousand": 1000}
_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?|[a-z]+", re.I)
_TRIAL = {"trial", "trials", "study", "studies"}


def _numbers(text: str) -> List[Tuple[str, float, str]]:
    """(kind, value, words around it). Kind is count ("7 recruiting trials"), phase or other."""
    toks = [t.lower() for t in _TOKEN.findall(text.replace("-", " "))]
    out, i, prev_phase_end = [], 0, -1
    while i < len(toks):
        start, total, part, found = i, 0.0, 0.0, False
        if toks[i][0].isdigit():
            total, found, i = float(toks[i].replace(",", "").rstrip(".")), True, i + 1
        else:
            while i < len(toks) and (toks[i] in _VALUE or (found and toks[i] in _SCALE)
                                     or (found and toks[i] == "and" and i + 1 < len(toks)
                                         and toks[i - 1] in _SCALE and toks[i + 1] in _VALUE)):
                w = toks[i]
                # "one, two" and "three three" are separate numbers; "twenty three" is one
                if w in _VALUE and found and toks[i - 1] in _VALUE and not (
                        toks[i - 1] in _TENS and 0 < _VALUE[w] < 10):
                    break
                if w in _VALUE:
                    part += _VALUE[w]
                elif w == "hundred":
                    part *= 100
                elif w == "thousand":
                    total, part = total + part * 1000, 0.0
                found, i = True, i + 1
            total += part
        after = toks[i:i + 4]
        near = next((j for j, t in enumerate(after) if t in _TRIAL), None)
        if not found:
            # "no recruiting trials" is a claim of zero; "no more trials" is not
            if toks[i] == "no" and any(t in _TRIAL for t in toks[i + 1:i + 4]) and not (
                    {"more", "other", "further"} & set(toks[i + 1:i + 4])):
                out.append(("count", 0.0, " ".join(toks[i:i + 4])))
            i += 1
            continue
        before = toks[start - 1] if start else ""
        # "phase 2 and 3": the second number is a phase too
        paired = before in ("and", "or") and prev_phase_end == start - 1
        kind = ("phase" if before in ("phase", "phases") or paired
                else "count" if near is not None else "other")
        if kind == "phase":
            prev_phase_end = i
        if kind == "other" and toks[start:i] == ["one"]:
            continue  # "one moment", "the next one"
        out.append((kind, total, " ".join(toks[max(0, start - 1):i + 3])))
    return out


def truth_check(spoken: Iterable[str], tool_results: Iterable[str]) -> dict:
    """Compare every number the agent spoke with what the tools returned in the same call.

    shortcut: numbers only. A wrong title or sponsor passes; add entity matching before
    relying on this for anything but a demo.
    """
    facts = [n for r in tool_results for n in _numbers(r)]
    claims = [n for s in spoken for n in _numbers(s)]
    misses = [words for kind, value, words in claims
              if not any(value == v and kind in ("other", k) for k, v, _ in facts)]
    return {"checked": len(claims), "matched": len(claims) - len(misses), "misses": misses}
