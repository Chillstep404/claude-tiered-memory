"""Episodes: a short summary of each Claude session ("Fixed the visualizer's beat sync").

Stored in episodes.json next to memory.json:
  {"version": 1, "items": [{"id", "session", "scope", "started", "ended", "summary", "source"}]}
One episode per session; the background fact picker keeps it up to date as the chat goes on.
"""
from __future__ import annotations

import json
import math
import os
import time
import uuid
from pathlib import Path

from store import data_dir, file_lock
from tiered_memory import GLOBAL, _cos, _trigrams, similarity, tokens

MAX_EPISODES = 1000
MAX_SUMMARY = 400


def path() -> Path:
    return data_dir() / "episodes.json"


def load() -> list[dict]:
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
        items = raw.get("items", []) if isinstance(raw, dict) else []
        return [e for e in items if isinstance(e, dict) and e.get("summary")]
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    items = sorted(items, key=lambda e: e.get("ended", 0))[-MAX_EPISODES:]
    p = path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "items": items}, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def for_session(session: str) -> dict | None:
    return next((e for e in load() if e.get("session") == session), None)


def upsert(session: str, scope: str, summary: str, source: str = "ai",
           started: float | None = None, blocked=None) -> dict | None:
    """Create or replace the summary of a session. `blocked(text)` returns a never-save rule or None."""
    summary = " ".join(str(summary or "").split())[:MAX_SUMMARY]
    if not summary or (blocked and blocked(summary)):
        return None
    now = time.time()
    with file_lock(path()):
        items = load()
        ep = next((e for e in items if session and e.get("session") == session), None)
        if ep and ep.get("source") == "ai" and source != "ai":
            return ep                       # never overwrite an AI summary with the rough fallback
        if not ep:
            ep = {"id": uuid.uuid4().hex[:8], "session": session, "scope": scope or GLOBAL,
                  "started": started or now}
            items.append(ep)
        ep.update(summary=summary, ended=now, source=source)
        if scope and scope != GLOBAL:
            ep["scope"] = scope
        _save(items)
    return ep


def delete(episode_id: str) -> bool:
    with file_lock(path()):
        items = load()
        keep = [e for e in items if e.get("id") != episode_id]
        if len(keep) == len(items):
            return False
        _save(keep)
    return True


def forget_matching(blocked) -> int:
    """Remove episodes that a never-save rule now covers."""
    with file_lock(path()):
        items = load()
        keep = [e for e in items if not blocked(e["summary"])]
        if len(keep) != len(items):
            _save(keep)
    return len(items) - len(keep)


def recent(scope: str | None = None, limit: int = 5, exclude_session: str = "") -> list[dict]:
    """Newest first. With a project scope, that project's sessions only."""
    items = [e for e in load() if e.get("session") != exclude_session or not exclude_session]
    if scope and scope != GLOBAL:
        items = [e for e in items if e.get("scope") == scope]
    items.sort(key=lambda e: e.get("ended", 0), reverse=True)
    return items[:limit]


def search(query: str, scope: str | None = None, limit: int = 8, encode=None) -> list[dict]:
    """Find sessions by what was done in them (words, fuzzy, and meaning when available)."""
    items = load()
    if scope and scope != GLOBAL:
        items = [e for e in items if e.get("scope") == scope]
    if not query.strip():
        return sorted(items, key=lambda e: e.get("ended", 0), reverse=True)[:limit]
    q = set(tokens(query))
    qv = encode(query) if encode else None
    scored = []
    now = time.time()
    for e in items:
        words = set(tokens(e["summary"] + " " + e.get("scope", "")))
        hit = sum(1.0 if w in words else (0.8 if any(_cos(_trigrams(w), _trigrams(x)) >= 0.55 for x in words) else 0.0)
                  for w in q)
        s = hit / (len(q) or 1) + similarity(query, e["summary"])
        if qv is not None:
            try:
                from embed import cosine
                s += 1.5 * max(0.0, cosine(qv, encode(e["summary"])) - 0.15)
            except Exception:
                pass
        if s > 0.2:
            age_days = (now - e.get("ended", now)) / 86400
            scored.append((s * (1 + 0.3 * math.exp(-age_days / 30)), e))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [e for _, e in scored[:limit]]


def when(e: dict) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(e.get("ended") or e.get("started") or 0))


def line(e: dict) -> str:
    where = f" [{e['scope']}]" if e.get("scope", GLOBAL) != GLOBAL else ""
    return f"- {when(e)}{where}: {e['summary']}"
