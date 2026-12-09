"""Cheap, offline fact spotting in the user's own messages (English + some Finnish).

Turns first-person statements into third-person memories:
  "I love pixel art"            -> "User likes pixel art"        (preference)
  "my name is Bix"              -> "User's name is Bix"          (identity)
  "always answer in Finnish"    -> "User wants Claude to always answer in Finnish" (instruction)
  "pidän kahvista"              -> "User likes kahvista"
These are guesses, so they go to the grey area with confidence 0.55 until Claude or
the user confirms them. Repeating one on another day still counts as a mention.
"""
from __future__ import annotations

import re

MAX_LEN = 140

# (pattern, template, kind). {0} is the captured rest of the clause.
_RULES = [
    # identity
    (r"^(?:my name is|i'm called|i am called|call me)\s+(.+)", "User's name is {0}", "identity"),
    (r"^i (?:live|am living|'m living) in\s+(.+)", "User lives in {0}", "identity"),
    (r"^i(?:'m| am) from\s+(.+)", "User is from {0}", "identity"),
    (r"^i(?:'m| am)\s+(\d{1,3})\s*(?:years? old|yo)?$", "User is {0} years old", "identity"),
    (r"^i work (?:as|at|in)\s+(.+)", "User works {m} {0}", "identity"),
    (r"^my (?:job|work) is\s+(.+)", "User's job is {0}", "identity"),
    (r"^my pronouns are\s+(.+)", "User's pronouns are {0}", "identity"),
    (r"^i (?:hate|don't like|do not like|dislike) (?:it )?when you\s+(.+)", "User wants Claude to not {0}",
     "instruction"),
    (r"^i (?:like|love) (?:it )?when you\s+(.+)", "User likes it when Claude {0}", "instruction"),
    # preferences
    (r"^my fav(?:ou?rite)?\s+(\w+)\s+is\s+(.+)", "User's favorite {0} is {1}", "preference"),
    (r"^i (?:really |also |just |still |do |totally |absolutely )*(?:love|like|enjoy|adore)\s+(.+)", "User likes {0}", "preference"),
    (r"^i (?:really )?(?:hate|dislike|can't stand)\s+(.+)", "User dislikes {0}", "preference"),
    (r"^i (?:don't|do not) (?:really )?(?:like|enjoy)\s+(.+)", "User does not like {0}", "preference"),
    (r"^i (?:prefer|would rather use)\s+(.+)", "User prefers {0}", "preference"),
    # projects
    (r"^i(?:'m| am) (?:making|building|working on|developing|creating)\s+(.+)",
     "User is working on {0}", "project"),
    (r"^my (?:project|game|app|bot|character) (?:is|is called)\s+(.+)",
     "User's project is {0}", "project"),
    # instructions for Claude
    (r"^(?:please\s+)?(always|never)\s+(.+)", "User wants Claude to {0} {1}", "instruction"),
    (r"^(?:please\s+)?(?:don't|do not) ever\s+(.+)", "User wants Claude to never {0}", "instruction"),
    (r"^from now on,?\s+(.+)", "User wants Claude to {0} from now on", "instruction"),
    (r"^remember (?:that\s+)?(.+)", "{0}", None),
    # Finnish
    (r"^nimeni on\s+(.+)", "User's name is {0}", "identity"),
    (r"^asun\s+(.+)", "User lives in {0}", "identity"),
    (r"^olen kotoisin\s+(.+)", "User is from {0}", "identity"),
    (r"^olen\s+(\d{1,3})\s*(?:-?vuotias)?$", "User is {0} years old", "identity"),
    (r"^(?:pidän|tykkään|rakastan)\s+(.+)", "User likes {0}", "preference"),
    (r"^en (?:pidä|tykkää)\s+(.+)", "User does not like {0}", "preference"),
    (r"^vihaan\s+(.+)", "User dislikes {0}", "preference"),
    (r"^lempi(\w+)ni on\s+(.+)", "User's favorite {0} is {1}", "preference"),
    (r"^teen\s+(.+)", "User is working on {0}", "project"),
    (r"^(?:vastaa|kirjoita) aina\s+(.+)", "User wants Claude to always reply {0}", "instruction"),
    (r"^älä (?:koskaan )?(.+)", "User wants Claude to never {0}", "instruction"),
]
_COMPILED = [(re.compile(p, re.I), t, k) for p, t, k in _RULES]

# Clauses that look like statements but aren't lasting facts.
_SKIP = re.compile(r"\b(if|would|could|should i|maybe|might|wonder|think you|"
                   r"jos|ehkä|voisitko)\b", re.I)
_VAGUE = re.compile(r"^(it|this|that|them|how|what|when|the way|your|you|so|too|"
                    r"se|tämä|tuo|sitä|tätä)\b", re.I)
_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+|;\s*|,\s*(?:and|but|ja|mutta)\s+|\s+(?:but|mutta)\s+"
                    r"|\s+and\s+(?=(?:i|i'm|my)\b)|\s+ja\s+(?=(?:olen|asun|pidän|nimeni)\b)", re.I)
_LEAD = re.compile(r"^(?:(?:hi|hey|hello|yo|moi|hei|terve|also|and|btw|by the way|oh|ok|okay|well|"
                   r"so|just so you know|fyi|muuten|ja|no)\b[,!.\s]*)+", re.I)
_FIRST_PERSON = [(r"\bmy\b", "their"), (r"\bmine\b", "theirs"), (r"\bme\b", "them"),
                 (r"\bmyself\b", "themselves"), (r"\bI'm\b", "they're"), (r"\bI\b", "they")]


def _third_person(s: str) -> str:
    for p, r in _FIRST_PERSON:
        s = re.sub(p, r, s, flags=re.I)
    return s


def _tidy(s: str) -> str:
    s = s.strip().strip("\"'“”").rstrip(".!,;: ")
    for _ in range(3):
        s = re.sub(r"[,\s]+(?:please|pls|thanks|thank you|kiitos|lol|haha|xd|:\)|:d|btw|too|also|anyway|"
                   r"though|tbh|honestly|a lot|so much|very much|myös|kans)$", "", s, flags=re.I)
    return s.rstrip(".!,;: ")


def extract(message: str) -> list[tuple[str, str | None]]:
    """Return [(memory_text, kind)] spotted in a user message."""
    found = []
    text = re.sub(r"```.*?```", " ", message, flags=re.S)       # ignore code blocks
    for clause in _SPLIT.split(text):
        c = _tidy(clause)
        if not c or len(c) > MAX_LEN or c.endswith("?") or _SKIP.search(c):
            continue
        c = _tidy(_LEAD.sub("", c))
        for rx, template, kind in _COMPILED:
            m = rx.match(c)
            if not m:
                continue
            groups = [_tidy(g) for g in m.groups()]
            if not groups[-1] or _VAGUE.match(groups[-1]) or len(groups[-1].split()) > 12:
                break
            if template == "{0}":                       # "remember that my ..." -> "User's ..."
                g = re.sub(r"^i(?:'m| am)\b", "User is", groups[0], flags=re.I)
                g = re.sub(r"^i\b", "User", g, flags=re.I)
                groups[0] = re.sub(r"^my\b", "User's", g, flags=re.I)
            groups = [_third_person(g) for g in groups]
            if "{m}" in template:                       # keep "as"/"at"/"in"
                template = template.replace("{m}", re.search(r"\b(as|at|in)\b", c, re.I).group(1))
            fact = template.format(*groups)
            found.append((fact[0].upper() + fact[1:], kind))
            break
    return found
