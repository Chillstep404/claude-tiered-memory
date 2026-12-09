"""Tell the user's own words apart from text written by machines.

Memory must only learn from what the user says. Things that are NOT the user:
- our own background Claude runs (TIERED_MEMORY_DISABLE=1)
- session types listed in config "skip_entrypoints" (e.g. remote-started ones)
- prompts that are really system text: <system-reminder>, <command-name>, task notifications
- instructions another AI wrote *about* the user ("the user's PC", "report back", ...)
- anything mentioning this plugin's own internals (test text, hook.py, memory.json)
"""
from __future__ import annotations

import os
import re


_SYSTEM_MARKERS = re.compile(
    r"<\s*(system-reminder|command-name|command-message|command-args|local-command-stdout|"
    r"task-notification|bash-input|bash-stdout|user-prompt-submit-hook|session-context|"
    r"cross-session-message|remote-control|wake|relay)\b|^\s*Caveat:|\[Request interrupted|"
    r"^\s*This session is being continued from a previous conversation", re.I | re.M)

_PLUGIN_INTERNALS = re.compile(
    r"tiered[-_ ]memory|TIERED_MEMORY|hook\.py|server\.py|memory\.json|"
    r"auto-noted|confirm_memory|forget_memory|claude-memory-plugin", re.I)

# An AI writing instructions about the user talks about them in the third person.
_THIRD_PERSON_ABOUT_USER = re.compile(
    r"\b(the user'?s?|the person'?s?|their (pc|computer|device|machine|desktop))\b|"
    r"\breport (back|the output|each step)\b|\bdon'?t (edit|touch) the\b", re.I)


def entrypoint() -> str:
    return os.environ.get("CLAUDE_CODE_ENTRYPOINT", "")


def automated_session(skip_entrypoints=()) -> bool:
    """Our own background runs, or session types listed in config "skip_entrypoints"
    (every hook logs its entrypoint to activity.log, so you can see which to add)."""
    if os.environ.get("TIERED_MEMORY_DISABLE") == "1":
        return True
    ep = entrypoint()
    # sdk-cli = `claude -p` print mode: scripts and one-off commands, not a conversation
    return bool(ep) and ep in ({"sdk-cli"} | set(skip_entrypoints or ()))


def is_machine_text(text: str) -> bool:
    """True if this 'user message' was most likely not typed by the user."""
    if not text:
        return True
    if _SYSTEM_MARKERS.search(text) or _PLUGIN_INTERNALS.search(text):
        return True
    if len(_THIRD_PERSON_ABOUT_USER.findall(text)) >= 2:
        return True
    long_and_listy = len(text) > 1200 and len(re.findall(r"^\s*(\d+\.|[a-z]\.|-)\s", text, re.M)) >= 4
    jsonish = text.count("{") + text.count("}") > 8 and text.count('"') > 12
    return long_and_listy or jsonish


def why_skipped(text: str) -> str:
    if _SYSTEM_MARKERS.search(text or ""):
        return "system text"
    if _PLUGIN_INTERNALS.search(text or ""):
        return "mentions the memory plugin itself"
    return "looks machine-written"
