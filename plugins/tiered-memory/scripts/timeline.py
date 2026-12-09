"""A day-by-day history of what memory learned, changed and forgot.

Built from memory.json (when facts were first learned and said again), the session summaries,
goals, reminders, and activity.log (promotions, forgetting, cleanup, privacy rules).
"""
from __future__ import annotations

import json
import time
from collections import Counter

import episodes
import goals
import reminders
import store

TYPES = {
    "learned": "Learned", "again": "Said again", "promoted": "Moved to long-term",
    "grey": "Moved to grey", "forgotten": "Forgotten", "merged": "Merged", "session": "Session",
    "goal": "Goal", "reminder": "Reminder", "privacy": "Privacy", "backup": "Backup",
}


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _hm(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def _activity() -> list[dict]:
    p = store.data_dir() / "activity.log"
    out = []
    for f in (p.with_suffix(".old.log"), p):
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            continue
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except Exception:
                pass
    return out


def events(days: int = 90) -> list[dict]:
    """[{"date", "time", "type", "text"}], newest first."""
    since = _day(time.time() - days * 86400)
    ev: list[dict] = []
    mem = store.open_memory()
    for m in mem.items:
        if m.tier == "short":
            continue
        ev.append({"date": _day(m.created), "time": _hm(m.created), "type": "learned",
                   "text": f"{m.text}  ({m.tier}, {m.kind})"})
        for d in m.mentions[1:]:
            ev.append({"date": d, "time": "", "type": "again", "text": m.text})
    for e in episodes.load():
        ev.append({"date": _day(e.get("ended", 0)), "time": _hm(e.get("started", 0)), "type": "session",
                   "text": e["summary"] + (f"  [{e['scope']}]" if e.get("scope") not in (None, "global") else "")})
    for g in goals.load():
        ev.append({"date": g.get("created", ""), "time": "", "type": "goal", "text": f"New goal: {g['text']}"})
        for u in g.get("updates") or []:
            ev.append({"date": u["date"], "time": "", "type": "goal", "text": f"{g['text']}: {u['note']}"})
    for r in reminders.load():
        ev.append({"date": r.get("created", ""), "time": "", "type": "reminder", "text": f"Reminder: {r['text']}"})
    for a in _activity():
        t = a.get("t", "")
        date, hm = t[:10], t[11:16]
        moved = a.get("moved") if a.get("event") == "cleanup" else (a if a.get("event") == "consolidate" else None)
        if moved:
            for key, typ in (("to_long", "promoted"), ("to_grey", "grey"), ("forgotten", "forgotten")):
                for text in moved.get(key) or []:
                    ev.append({"date": date, "time": hm, "type": typ, "text": text})
        if a.get("event") == "cleanup":
            for g in a.get("merged") or []:
                ev.append({"date": date, "time": hm, "type": "merged", "text": g.get("into", "")})
        elif a.get("event") == "never_save_added":
            ev.append({"date": date, "time": hm, "type": "privacy", "text": "New never-save rule"})
        elif a.get("event") == "private_mode" and a.get("on"):
            ev.append({"date": date, "time": hm, "type": "privacy", "text": "A chat used forget mode"})
        elif a.get("event") in ("export", "import"):
            ev.append({"date": date, "time": hm, "type": "backup", "text": a["event"].capitalize()})
    today = _day(time.time())
    ev = [e for e in ev if e["date"] and since <= e["date"] <= today]
    ev.sort(key=lambda e: (e["date"], e["time"]), reverse=True)
    return ev


def per_day(ev: list[dict], days: int = 30, kind: str = "learned") -> list[tuple[str, int]]:
    c = Counter(e["date"] for e in ev if e["type"] == kind)
    out = []
    for i in range(days - 1, -1, -1):
        d = _day(time.time() - i * 86400)
        out.append((d, c.get(d, 0)))
    return out
