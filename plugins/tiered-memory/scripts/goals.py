"""Goals the user is working towards, with progress notes and gentle check-ins.

Stored in goals.json next to memory.json:
  {"version": 1, "items": [{"id", "text", "scope", "status", "created", "updates": [{"date", "note"}],
                           "last_checkin"}]}
status: active / done / dropped. Session start lists active goals, and once a week (per goal) asks
Claude to check in briefly on one that hasn't moved.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

from store import data_dir, file_lock, log
from tiered_memory import GLOBAL, norm_scope, similarity

STATUSES = ("active", "done", "dropped")
CHECKIN_DAYS = 7


def path() -> Path:
    return data_dir() / "goals.json"


def load() -> list[dict]:
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
        return [g for g in raw.get("items", []) if isinstance(g, dict) and g.get("text")]
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    tmp = path().with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "items": items}, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path())


def get(goal_id: str) -> dict | None:
    return next((g for g in load() if g["id"] == goal_id), None)


def add(text: str, scope: str = GLOBAL, blocked=None) -> dict | None:
    text = " ".join(str(text or "").split()).rstrip(".")[:300]
    if not text or (blocked and blocked(text)):
        return None
    with file_lock(path()):
        items = load()
        for g in items:
            if g["status"] == "active" and similarity(g["text"], text) >= 0.7:
                return g
        g = {"id": uuid.uuid4().hex[:6], "text": text, "scope": norm_scope(scope), "status": "active",
             "created": time.strftime("%Y-%m-%d"), "updates": [], "last_checkin": time.time()}
        items.append(g)
        _save(items)
    log("goal_added", text=text)
    return g


def update(goal_id: str, note: str = "", status: str | None = None, text: str | None = None,
           blocked=None) -> dict | None:
    note = " ".join(str(note or "").split())[:300]
    if note and blocked and blocked(note):
        note = ""
    with file_lock(path()):
        items = load()
        g = next((x for x in items if x["id"] == goal_id), None)
        if not g:
            return None
        if note:
            g["updates"].append({"date": time.strftime("%Y-%m-%d"), "note": note})
            g["updates"] = g["updates"][-30:]
        if status in STATUSES:
            g["status"] = status
        if text:
            g["text"] = " ".join(text.split())[:300]
        g["last_checkin"] = time.time()
        _save(items)
    log("goal_updated", goal=g["text"], note=note, status=g["status"])
    return g


def delete(goal_id: str) -> bool:
    with file_lock(path()):
        items = load()
        keep = [g for g in items if g["id"] != goal_id]
        if len(keep) != len(items):
            _save(keep)
            return True
    return False


def active(scope: str | None = None) -> list[dict]:
    items = [g for g in load() if g["status"] == "active"]
    if scope is not None:
        items = [g for g in items if g.get("scope", GLOBAL) in (GLOBAL, scope)]
    return items


def needs_checkin(scope: str, now: float | None = None, mark: bool = False) -> dict | None:
    """The active goal that has gone quietest for a week or more (at most one per session)."""
    now = now or time.time()
    with file_lock(path()):
        items = load()
        quiet = [g for g in items if g["status"] == "active" and g.get("scope", GLOBAL) in (GLOBAL, scope)
                 and now - g.get("last_checkin", 0) >= CHECKIN_DAYS * 86400]
        if not quiet:
            return None
        g = min(quiet, key=lambda x: x.get("last_checkin", 0))
        if mark:
            g["last_checkin"] = now
            _save(items)
    return g


def line(g: dict) -> str:
    last = g["updates"][-1] if g.get("updates") else None
    where = f" [{g['scope']}]" if g.get("scope", GLOBAL) != GLOBAL else ""
    progress = f" | latest ({last['date']}): {last['note']}" if last else ""
    status = "" if g["status"] == "active" else f" ({g['status']})"
    return f"- ({g['id']}) {g['text']}{status}{where}{progress}"
