"""Dreaming: a nightly pass that looks across memories, sessions and goals for insights,
like "User starts many new projects late at night".

Runs after the daily cleanup (at most once per ~day). Local statistics always run; when background
AI is available, Claude (Haiku) also reads a digest and suggests up to 3 connections. Every insight
becomes a *grey* memory of kind "insight" flagged for review: Claude only mentions it as a question,
and it counts as known only after the user confirms it. Each run is kept in dreams.json.
"""
from __future__ import annotations

import json
import os
import time
from collections import Counter
from pathlib import Path

import episodes
import goals
import store
from mood import day_part
from tiered_memory import GLOBAL, SHORT, Blocked

MIN_SESSIONS = 5
KEEP_RUNS = 60


def path() -> Path:
    return store.data_dir() / "dreams.json"


def runs() -> list[dict]:
    try:
        return json.loads(path().read_text(encoding="utf-8")).get("runs", [])
    except Exception:
        return []


def _save_run(run: dict) -> None:
    rs = (runs() + [run])[-KEEP_RUNS:]
    tmp = path().with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "runs": rs}, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path())


def enabled() -> bool:
    return bool(store.config().get("dreaming", True))


def due(hours: float = 20) -> bool:
    rs = runs()
    return enabled() and (not rs or time.time() - rs[-1].get("t", 0) > hours * 3600)


# ---------------------------------------------------------------- local statistics
def stats(eps: list[dict] | None = None) -> dict:
    eps = episodes.load() if eps is None else eps
    parts = Counter(day_part(time.localtime(e.get("started", 0)).tm_hour) for e in eps if e.get("started"))
    first_seen: dict[str, float] = {}
    for e in sorted(eps, key=lambda e: e.get("started", 0)):
        s = e.get("scope", GLOBAL)
        if s != GLOBAL and s not in first_seen:
            first_seen[s] = e.get("started", 0)
    new_parts = Counter(day_part(time.localtime(t).tm_hour) for t in first_seen.values())
    weekdays = Counter(time.strftime("%A", time.localtime(e.get("started", 0))) for e in eps if e.get("started"))
    per_project = Counter(e.get("scope", GLOBAL) for e in eps if e.get("scope", GLOBAL) != GLOBAL)
    stalled = [g["text"] for g in goals.active()
               if time.time() - max([time.mktime(time.strptime(u["date"], "%Y-%m-%d")) for u in g["updates"]]
                                    or [time.mktime(time.strptime(g.get("created", "2000-01-01"), "%Y-%m-%d"))])
               > 21 * 86400]
    return {"sessions": len(eps), "session_parts": dict(parts), "new_project_parts": dict(new_parts),
            "projects_started": len(first_seen), "weekdays": dict(weekdays),
            "sessions_per_project": dict(per_project.most_common(8)), "stalled_goals": stalled}


def local_insights(st: dict) -> list[str]:
    out = []
    n = st["sessions"]
    if n >= MIN_SESSIONS:
        for part, c in st["session_parts"].items():
            if c / n >= 0.5:
                out.append(f"User does most of their sessions in the {part}")
    np_ = st["projects_started"]
    if np_ >= 3:
        for part, c in st["new_project_parts"].items():
            if c / np_ >= 0.6:
                out.append(f"User starts many new projects in the {part}")
    for g in st["stalled_goals"][:2]:
        out.append(f"User's goal \"{g}\" hasn't moved in 3+ weeks")
    return out


# ---------------------------------------------------------------- AI pass
PROMPT = """You are "dreaming" over the long-term memory an AI assistant keeps about one user: look for
patterns and connections across what's below that the user might find genuinely useful or interesting
(habits, how their projects relate, what tends to stall, what energizes them). Not flattery, not advice
lists, not things already stated as a memory, nothing about the assistant itself.

Memories:
{memories}

Recent sessions (date, part of day, project: summary):
{sessions}

Goals:
{goals}

Statistics: {stats}

Return 0-3 insights, each one short standalone sentence starting with "User", with the evidence in a few
words. Only include ones you are fairly confident in. Answer with ONLY:
{{"insights": [{{"text": "User ...", "evidence": "..."}}]}}"""


def ai_insights(mem, st: dict) -> list[dict]:
    import ai
    if not ai.ai_available():
        return []
    memories = "\n".join(f"- {m.text}" for m in mem.items if m.tier != SHORT and not m.review)[:6000]
    eps = sorted(episodes.load(), key=lambda e: e.get("ended", 0))[-60:]
    sessions = "\n".join(f"- {episodes.when(e)}, {day_part(time.localtime(e.get('started', 0)).tm_hour)}, "
                         f"{e.get('scope', GLOBAL)}: {e['summary']}" for e in eps)[:8000]
    gl = "\n".join(goals.line(g) for g in goals.load()[-20:]) or "(none)"
    res = ai.ask_claude(PROMPT.format(memories=memories or "(none)", sessions=sessions or "(none)", goals=gl,
                                      stats=json.dumps(st)))
    out = []
    for i in (res or {}).get("insights") or []:
        if isinstance(i, dict) and str(i.get("text", "")).strip():
            out.append({"text": " ".join(str(i["text"]).split())[:250],
                        "evidence": " ".join(str(i.get("evidence", "")).split())[:200]})
    return out[:3]


def dream(use_ai: bool = True) -> dict:
    """One dreaming pass. Returns the run record."""
    st = stats()
    found = [{"text": t, "evidence": "session statistics"} for t in local_insights(st)]
    with store.memory() as mem:
        if use_ai:
            found += ai_insights(mem, st)
        saved = []
        for ins in found:
            if mem.blocked_by(ins["text"]):
                continue
            before = {m.id for m in mem.items}
            try:
                m = mem.remember(ins["text"], subject="user", kind="insight", source="dream",
                                 confidence=0.45, importance=0.45)
            except Blocked:
                continue
            if m.id not in before:
                m.review = m.review or "insight"
                saved.append({**ins, "id": m.id})
    run = {"t": time.time(), "date": time.strftime("%Y-%m-%d %H:%M"), "stats": st, "insights": saved}
    _save_run(run)
    store.log("dream", insights=[i["text"] for i in saved])
    return run
