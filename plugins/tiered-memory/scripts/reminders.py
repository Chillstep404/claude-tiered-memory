"""Reminders: "remind me next session to finish the video".

Stored in reminders.json next to memory.json:
  {"version": 1, "items": [{"id", "text", "scope", "due", "created", "done", "shown"}]}
due is None for "next session", or a date (YYYY-MM-DD). A reminder shows at session start
(in its project, or anywhere if global) from its due date until Claude marks it done.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
import uuid
from pathlib import Path

from store import data_dir, file_lock, log
from tiered_memory import GLOBAL, norm_scope, similarity

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
FI_WEEKDAYS = ["maanantai", "tiistai", "keskiviikko", "torstai", "perjantai", "lauantai", "sunnuntai"]


def path() -> Path:
    return data_dir() / "reminders.json"


def load() -> list[dict]:
    try:
        raw = json.loads(path().read_text(encoding="utf-8"))
        return [r for r in raw.get("items", []) if isinstance(r, dict) and r.get("text")]
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    done = [r for r in items if r.get("done")]
    items = [r for r in items if not r.get("done")] + sorted(done, key=lambda r: r.get("done_at", 0))[-100:]
    tmp = path().with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "items": items}, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path())


def parse_when(when: str | None, today: dt.date | None = None) -> str | None:
    """'next session' -> None; 'tomorrow', 'in 3 days', 'friday', '2026-12-24' -> a date."""
    today = today or dt.date.today()
    w = (when or "").strip().lower()
    if not w or re.search(r"next (session|time|chat)|later|soon|seuraava", w):
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", w):
        return w
    if w in ("today", "tänään"):
        return today.isoformat()
    if w in ("tomorrow", "huomenna"):
        return (today + dt.timedelta(days=1)).isoformat()
    m = re.search(r"in (\d+|a|one|two|three) (day|week|month)s?", w) or \
        re.search(r"(\d+) (päivän|viikon|kuukauden)", w)
    if m:
        n = {"a": 1, "one": 1, "two": 2, "three": 3}.get(m.group(1)) or int(m.group(1))
        unit = {"päivän": "day", "viikon": "week", "kuukauden": "month"}.get(m.group(2), m.group(2))
        days = n * {"day": 1, "week": 7, "month": 30}[unit]
        return (today + dt.timedelta(days=days)).isoformat()
    if "next week" in w or "ensi viikolla" in w:
        return (today + dt.timedelta(days=7 - today.weekday())).isoformat()
    for names in (WEEKDAYS, FI_WEEKDAYS):
        for i, name in enumerate(names):
            if name in w:
                ahead = (i - today.weekday()) % 7 or 7
                return (today + dt.timedelta(days=ahead)).isoformat()
    return None


def add(text: str, when: str | None = None, scope: str = GLOBAL, blocked=None) -> dict | None:
    text = " ".join(str(text or "").split()).rstrip(".")[:300]
    if not text or (blocked and blocked(text)):
        return None
    with file_lock(path()):
        items = load()
        for r in items:                      # same reminder again: keep one
            if not r.get("done") and similarity(r["text"], text) >= 0.7:
                if when:
                    r["due"] = parse_when(when)
                _save(items)
                return r
        r = {"id": uuid.uuid4().hex[:6], "text": text, "scope": norm_scope(scope), "due": parse_when(when),
             "created": time.strftime("%Y-%m-%d"), "done": False, "shown": 0}
        items.append(r)
        _save(items)
    log("reminder_added", text=text, due=r["due"] or "next session")
    return r


def complete(reminder_id: str) -> dict | None:
    with file_lock(path()):
        items = load()
        r = next((x for x in items if x["id"] == reminder_id and not x.get("done")), None)
        if r:
            r["done"], r["done_at"] = True, time.time()
            _save(items)
    return r


def delete(reminder_id: str) -> bool:
    with file_lock(path()):
        items = load()
        keep = [x for x in items if x["id"] != reminder_id]
        if len(keep) != len(items):
            _save(keep)
            return True
    return False


def due(scope: str = GLOBAL, today: dt.date | None = None, mark_shown: bool = False) -> list[dict]:
    """Open reminders due now for this project (and global ones)."""
    today_s = (today or dt.date.today()).isoformat()
    with file_lock(path()):
        items = load()
        out = [r for r in items if not r.get("done") and (r.get("due") or "") <= today_s
               and r.get("scope", GLOBAL) in (GLOBAL, scope)]
        if mark_shown and out:
            for r in out:
                r["shown"] = r.get("shown", 0) + 1
            _save(items)
    return out


def open_items() -> list[dict]:
    return [r for r in load() if not r.get("done")]


def line(r: dict) -> str:
    when = f" (due {r['due']})" if r.get("due") else ""
    where = f" [{r['scope']}]" if r.get("scope", GLOBAL) != GLOBAL else ""
    return f"- ({r['id']}) {r['text']}{when}{where}"


# "remind me (next session / tomorrow / on friday) to ..." in the user's own words
_ASK = re.compile(
    r"\bremind me(?: (?P<w1>next (?:session|time|chat)|tomorrow|today|later|in \d+ (?:days?|weeks?)|"
    r"(?:on |next )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|next week))?"
    r"(?: to| that| about)? (?P<what>[^.!?\n]{3,200})", re.I)
_ASK_FI = re.compile(r"\bmuistuta (?:minua )?(?P<w1>huomenna|ensi kerralla|ensi viikolla)? ?(?P<what>[^.!?\n]{3,200})",
                     re.I)


def from_text(text: str) -> tuple[str, str | None] | None:
    m = _ASK.search(text) or _ASK_FI.search(text)
    if not m:
        return None
    what = m.group("what").strip()
    w2 = re.search(r"\s+(next (?:session|time)|tomorrow|today|in \d+ (?:days?|weeks?)|next week|"
                   r"on (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))$", what, re.I)
    when = m.group("w1")
    if w2:
        when = when or w2.group(1)
        what = what[:w2.start()].strip()
    return (what[:1].upper() + what[1:], when) if len(what) >= 3 else None
