"""Mood and energy patterns: notices things like "tired in the mornings" so Claude can adapt its tone.

Only labels are kept (no text): moods.json holds [{"date", "hour", "weekday", "label", "scope", "session"}].
Patterns found in them become *grey* memories (kind "mood") flagged for review: Claude has to ask the
user and confirm before relying on one. Turn it all off with config "mood_tracking": false.
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import defaultdict
from pathlib import Path

from store import config, data_dir, file_lock, log

LABELS = ("tired", "energetic", "stressed", "hyped", "frustrated", "calm", "happy", "down", "focused")
PARTS = (("night", range(0, 5)), ("morning", range(5, 12)), ("afternoon", range(12, 18)),
         ("evening", range(18, 23)), ("night", range(23, 24)))
MIN_DAYS = 3          # a pattern needs this many different days
MIN_SHARE = 0.4       # ...and this share of the mood notes in that part of the day
KEEP = 2000

_WORDS = {
    "tired": r"\b(?:i'?m|i am|feeling|so|really|super) (?:so |really |very |pretty )?(?:tired|exhausted|sleepy|drained|"
             r"worn out)\b|\bväsynyt\b|\bväsyttää\b",
    "stressed": r"\b(?:i'?m|i am|feeling|so) (?:so |really |very )?(?:stressed|overwhelmed|anxious)\b|\bstressaa\b",
    "hyped": r"\b(?:i'?m|i am|so) (?:so |really |super )?(?:hyped|excited|pumped|stoked)\b|\binnoissani\b",
    "frustrated": r"\b(?:i'?m|i am|so) (?:so |really )?(?:frustrated|annoyed|fed up)\b|\bärsyttää\b|\bturhauttaa\b",
    "happy": r"\b(?:i'?m|i am|feeling) (?:so |really )?(?:happy|great|good today)\b|\biloinen\b",
    "down": r"\b(?:i'?m|i am|feeling) (?:so |really |a bit )?(?:sad|down|low)\b|\bsurullinen\b",
    "energetic": r"\b(?:i'?m|i am|feeling) (?:so |really )?(?:energetic|full of energy|wide awake)\b|\bpirteä\b",
}


def enabled() -> bool:
    return bool(config().get("mood_tracking", True))


def path() -> Path:
    return data_dir() / "moods.json"


def load() -> list[dict]:
    try:
        return [x for x in json.loads(path().read_text(encoding="utf-8")).get("items", []) if isinstance(x, dict)]
    except Exception:
        return []


def _save(items: list[dict]) -> None:
    tmp = path().with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "items": items[-KEEP:]}, indent=0), encoding="utf-8")
    os.replace(tmp, path())


def day_part(hour: int) -> str:
    return next(name for name, hours in PARTS if hour in hours)


def detect(text: str) -> str | None:
    """A mood the user plainly states about themselves right now, or None."""
    t = text.lower()
    for label, rx in _WORDS.items():
        if re.search(rx, t):
            return label
    return None


def note(label: str, session: str = "", scope: str = "global", now: float | None = None) -> bool:
    """Record one mood label (once per session per label)."""
    if not enabled() or label not in LABELS:
        return False
    now = now or time.time()
    lt = time.localtime(now)
    with file_lock(path()):
        items = load()
        if session and any(x.get("session") == session and x["label"] == label for x in items):
            return False
        items.append({"date": time.strftime("%Y-%m-%d", lt), "hour": lt.tm_hour, "weekday": lt.tm_wday,
                      "label": label, "scope": scope, "session": session[:12]})
        _save(items)
    log("mood_noted", label=label)
    return True


def patterns(items: list[dict] | None = None) -> list[str]:
    """Sentences for moods that keep showing up at the same time of day, or around one project."""
    items = load() if items is None else items
    by_part: dict[str, list[dict]] = defaultdict(list)
    for x in items:
        by_part[day_part(int(x.get("hour", 12)))].append(x)
    out = []
    for part, xs in by_part.items():
        for label in LABELS:
            days = {x["date"] for x in xs if x["label"] == label}
            share = sum(x["label"] == label for x in xs) / len(xs)
            if len(days) >= MIN_DAYS and share >= MIN_SHARE:
                out.append(f"User often feels {label} in the {part}")
    by_scope: dict[str, set] = defaultdict(set)
    for x in items:
        if x["label"] in ("hyped", "frustrated", "stressed") and x.get("scope", "global") != "global":
            by_scope[(x["label"], x["scope"])].add(x["date"])
    for (label, scope), days in by_scope.items():
        if len(days) >= MIN_DAYS:
            out.append(f"User often gets {label} working on {scope}")
    return out


def refresh(mem) -> list[str]:
    """Turn patterns into grey, review-flagged mood memories. Returns the new ones."""
    if not enabled():
        return []
    added = []
    for text in patterns():
        if mem.blocked_by(text) or mem.blocked_by("mood"):
            continue
        before = {m.id for m in mem.items}
        m = mem.remember(text, subject="user", kind="mood", source="mood", confidence=0.45, importance=0.5)
        if m.id not in before:
            m.review = "mood"
            added.append(text)
    return added


def forget_all() -> None:
    with file_lock(path()):
        _save([])
