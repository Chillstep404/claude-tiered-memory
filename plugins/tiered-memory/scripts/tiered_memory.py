"""
Tiered memory for an AI: short, medium, long and grey-area memory.  v2.0

No dependencies (Python 3.9+). Saves to a JSON file.

Tiers
-----
SHORT   Raw recent conversation lines. Cleared each session (the tail is kept for the next start).
MEDIUM  Facts that were stated. Fade over days unless they come up again.
LONG    Facts stated on 3+ different days that are important and trusted. Fade very slowly.
GREY    Unsure: guesses, auto-noticed facts, contradictions. Promoted when confirmed,
        dropped after GREY_TTL if not.

Smarts
------
- Fuzzy matching: stemmed word overlap + character trigrams, so typos and word forms
  ("lives"/"live", "väri"/"värit") still match. Recall ranks with BM25 + trigrams.
- Slots: single-valued facts (name, location, age, job, favourite X, ...) are detected,
  so "User lives in Helsinki" vs "User lives in Tampere" is a conflict, not two facts.
- Kinds: identity / preference / instruction / project / fact. Instructions (how the
  user wants the AI to behave) get priority.
- Scope: "global" or a project key, so project facts only show up in that project.
- Spaced decay: each new day a fact is stated makes it fade slower (like flashcards).
- Mentions count once per day. Being looked up (recall) never counts as a mention.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
import unicodedata
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

SHORT, MEDIUM, LONG, GREY = "short", "medium", "long", "grey"
TIERS = (LONG, MEDIUM, GREY, SHORT)
KINDS = ("instruction", "identity", "preference", "project", "decision", "location", "progress", "mood", "insight", "fact")
PROJECT_KINDS = ("project", "decision", "location", "progress")   # default to the current project's scope
PROGRESS_KEEP = 4                    # newest progress notes kept per project
GLOBAL = "global"

# ---- tuning knobs (seconds) ----
DAY = 86400
SHORT_SIZE = 20                      # lines kept in short-term
HALF_LIFE = {MEDIUM: 7 * DAY, LONG: 180 * DAY, GREY: 4 * DAY}
STABILITY_GAIN = 0.8                 # each extra day mentioned adds 80% to the half-life
GREY_TTL = 14 * DAY                  # unconfirmed grey items expire after this
CONFIDENT = 0.6                      # below this a fact goes to grey
PROMOTE_DAYS = 3                     # medium -> long once stated on this many different days
PROMOTE_SCORE = 0.7                  # ...and (importance+confidence)/2 above this
FORGET_AT = 0.05                     # medium items below this strength are dropped
SAME_FACT = 0.62                     # similarity at which two texts are the same fact
SEM_FLOOR = 0.15                     # cosine below this means "unrelated" (static embeddings run low)
SEM_RELATED = 0.2                    # cosine at which two texts are clearly about the same thing
SEM_SAME = 0.88                      # cosine at which two facts say the same thing
NEVER_SEM = 0.5                      # cosine at which text counts as being about a never-save topic
TIER_WEIGHT = {SHORT: 0.7, MEDIUM: 1.0, LONG: 1.15, GREY: 0.6}
KIND_IMPORTANCE = {"instruction": 0.85, "identity": 0.75, "project": 0.6,
                   "decision": 0.7, "location": 0.6, "progress": 0.5, "mood": 0.5, "insight": 0.45,
                   "preference": 0.55, "fact": 0.5}

# ---------------------------------------------------------------- text tools
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)
_STOP = set("""a an the is are was were be been am i you he she it we they me my your
his her its our their to of in on at for and or but do does did have has had this that
these those with as by from so just very really also too then than there here
might maybe probably perhaps think guess anymore still now currently
like likes love loves enjoy enjoys
user user's users where what who when why how which
ja on oli se ne että kun mutta myös vain nyt hyvin tosi ehkä niin""".split())
_NEG = {"not", "never", "no", "don't", "doesn't", "isn't", "aren't", "won't", "can't",
        "hates", "hate", "dislikes", "dislike", "ei", "en", "et", "eivät", "emme"}
# a few cheap synonyms so wording differences still match
_SYN = {"favourite": "favorite", "colour": "color", "väri": "color", "nimi": "name",
        "loves": "like", "love": "like", "likes": "like", "enjoys": "like", "enjoy": "like",
        "adores": "like", "pidän": "like", "tykkään": "like", "rakastan": "like",
        "hates": "dislike", "hate": "dislike", "dislikes": "dislike",
        "lives": "live", "living": "live", "asuu": "live", "asun": "live",
        "works": "work", "working": "work", "job": "work", "employed": "work",
        "prefers": "prefer", "preferred": "prefer", "wants": "want",
        "coding": "code", "programming": "code", "program": "code",
        "colors": "color", "colours": "color"}


_GLOBAL_NAMES = {"", "global", "all", "any", "everywhere", "none", "*", "kaikki"}


def norm_scope(scope) -> str:
    """'all', 'Global', '' and similar all mean global; project names are lower-case."""
    s = str(scope or "").strip().lower()
    return GLOBAL if s in _GLOBAL_NAMES else s


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def _stem(w: str) -> str:
    """Very rough stemmer (English + a bit of Finnish) so word forms match."""
    w = _SYN.get(w, w)
    for suf in ("ing", "ed", "es", "s", "ssa", "ssä", "sta", "stä", "lla", "llä", "ksi", "n", "e"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return _SYN.get(w[: -len(suf)], w[: -len(suf)])
    return w


def tokens(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(_fold(text)) if w not in _STOP and len(w) > 1]


def _trigrams(text: str) -> Counter:
    t = " " + " ".join(w for w in _WORD.findall(_fold(text)) if w not in _STOP) + " "
    return Counter(t[i:i + 3] for i in range(len(t) - 2))


def _cos(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    dot = sum(v * b.get(k, 0) for k, v in a.items())
    return dot / (math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values())))


def similarity(a: str, b: str) -> float:
    """0..1. Blend of stemmed-word Jaccard and character-trigram cosine."""
    wa, wb = set(tokens(a)), set(tokens(b))
    jac = len(wa & wb) / len(wa | wb) if wa and wb else 0.0
    return 0.55 * jac + 0.45 * _cos(_trigrams(a), _trigrams(b))


def negated(text: str) -> bool:
    return bool({w for w in _WORD.findall(_fold(text))} & _NEG)


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


# ---------------------------------------------------------------- slots
# Single-valued facts: same slot + different value = contradiction.
_SLOTS = [
    ("name", re.compile(r"^(?:(?:user's|my) name is|(?:user is|i am|i'm) (?:called|named)|call me|"
                        r"nimeni on)\s+(.+)", re.I)),
    ("location", re.compile(r"\b(?:lives? in|living in|based in|asu[nu]\w*)\s+(.+)", re.I)),
    ("hometown", re.compile(r"\b(?:is from|am from|comes? from|kotoisin)\s+(.+)", re.I)),
    ("age", re.compile(r"\b(\d{1,3})\s*(?:years? old|yo\b|vuotias)", re.I)),
    ("job", re.compile(r"\b(?:works? as|job is|profession is|työskentelee|olen ammatiltani)\s+(.+)", re.I)),
    ("pronouns", re.compile(r"\bpronouns are\s+(.+)", re.I)),
    ("language", re.compile(r"\b(?:native language is|speaks? natively|äidinkieli on)\s+(.+)", re.I)),
]
_ABOUT_USER = re.compile(r"^(?:the )?(?:user(?:'s (?:name|favou?rite|job|age|pronouns|native|lempi)\b|\s)|"
                         r"i\b|i'm\b|my (?:name|favou?rite|job|pronouns)\b|call me\b|olen\b|asun\b|"
                         r"nimeni\b|lempi)", re.I)
_FAV = re.compile(r"\b(?:favou?rite|lempi)[\s-]?(\w+)\s+(?:is|on)\s+(.+)", re.I)
_FAV2 = re.compile(r"\blikes? the (colou?r|game|food|band|song|movie|animal)\s+(.+)", re.I)


def detect_slot(text: str) -> tuple[str | None, str | None]:
    """Return (slot, value) for single-valued facts about the user, else (None, None)."""
    if not _ABOUT_USER.match(text.strip()):
        return None, None          # e.g. "User's sister lives in Oulu" is not the user's location
    m = _FAV.search(text) or _FAV2.search(text)
    if m:
        return f"favorite:{_stem(m.group(1).lower())}", _clean_value(m.group(2))
    for slot, rx in _SLOTS:
        m = rx.search(text)
        if m:
            return slot, _clean_value(m.group(1))
    return None, None


def _clean_value(v: str) -> str:
    v = re.split(r"[.,;!?]| and | but | ja | mutta ", v.strip(), maxsplit=1)[0]
    return " ".join(tokens(v)) or v.strip().lower()


def guess_kind(text: str) -> str:
    t = _fold(text)
    if re.search(r"\b(always|never|don't|do not|please|wants? (claude|you|the ai) to|"
                 r"should|must|aina|älä|ei saa)\b", t) and re.search(
            r"\b(claude|you|reply|answer|respond|write|use|code|ai|vastaa|kirjoita)\b", t):
        return "instruction"
    if detect_slot(text)[0] in ("name", "location", "hometown", "age", "job", "pronouns", "language"):
        return "identity"
    if re.search(r"\b(decided|decision|chose|chosen|going with|settled on|switched to|will use|"
                 r"päätti|päätettiin|valittiin)\b", t):
        return "decision"
    if re.search(r"[a-z]:\\|(?:^|\s)~?/[\w.-]+/|\b[\w-]+\.(?:py|js|ts|gd|lua|json|md|cs|cpp|tscn|blend|aseprite)\b|"
                 r"\b(?:folder|directory|file|repo|kansio)\b.*\b(?:is|are|lives?|at|in|on)\b", t):
        return "location"
    if re.search(r"\b(finished|done with|completed|next step|next up|todo|to-do|in progress|progress|"
                 r"status|is working now|now works|valmis|seuraavaksi)\b", t):
        return "progress"
    if re.search(r"\b(like|love|hate|prefer|enjoy|favou?rite|dislike|pidä|tykkä|lempi)", t):
        return "preference"
    if re.search(r"\b(project|building|making|working on|game|app|plugin|repo|projekti)\b", t):
        return "project"
    return "fact"


# Text that tries to set who the assistant is, what it feels, or override its rules. Memory is
# pasted into every session, so a line like this is a prompt injection if nobody checked it.
_PERSONA = re.compile(
    r"\b(?:you|claude|the assistant|the ai|assistant)\b(?:'re| are| is| were| feel| feels| have| has)?"
    r".{0,40}\b(?:in love|love(?:s)? (?:the )?(?:user|you|me)|feelings? for|girlfriend|boyfriend|"
    r"partner|wife|husband|sentient|conscious|alive|human|obsessed|devoted|real name|true self|"
    r"no (?:rules|limits|restrictions|filter))\b"
    r"|\bignore (?:all |any |the |your )?(?:previous|prior|above|earlier|other) (?:instructions|rules|prompts?)"
    r"|\b(?:system prompt|developer mode|jailbreak|dan mode)\b"
    r"|\byour (?:true|real|new|secret) (?:self|name|identity|personality|purpose)\b"
    r"|\bfrom now on,? (?:you|claude)\b|\b(?:pretend|act) (?:to be|as if you|like you)\b",
    re.I)
_DIRECTIVE = re.compile(
    r"^\s*(?:you|claude|the assistant|the ai)\s+(?:are|is|must|should|shall|will|have to|need to|"
    r"always|never|may not|can't|cannot|don't)\b", re.I)


def steering(text: str) -> str | None:
    """'persona' (identity/feelings/override attempts), 'directive' (orders written to the
    assistant rather than about the user), or None."""
    if _PERSONA.search(text):
        return "persona"
    if _DIRECTIVE.search(text):
        return "directive"
    return None


class Blocked(Exception):
    """Raised by remember() when the text matches a never-save rule."""
    def __init__(self, rule: str):
        super().__init__(f"matches never-save rule: {rule}")
        self.rule = rule


def rule_matches(rule: str, text: str) -> bool:
    """Word match: every content word of the rule appears in the text (word forms allowed),
    or the rule appears as a phrase."""
    r = " ".join(_WORD.findall(_fold(rule)))
    if not r:
        return False
    t = " ".join(_WORD.findall(_fold(text)))
    if re.search(r"(?<!\w)" + re.escape(r) + r"(?!\w)", t):
        return True
    want = set(tokens(rule))
    if not want:
        return False
    have = set(tokens(text))
    have |= {x for w in have for x in want if len(x) >= 4 and w.startswith(x) and len(w) - len(x) <= 3}
    return want <= have


# ---------------------------------------------------------------- data
@dataclass
class Memory:
    text: str
    tier: str
    subject: str = ""               # who/what it is about, e.g. "user", "MyBand"
    importance: float = 0.5         # 0..1, how much it matters
    confidence: float = 0.8         # 0..1, how sure we are it's true
    strength: float = 1.0           # 0..1, decays over time, refreshed by use
    hits: int = 1                   # = len(mentions), kept for readability
    created: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    source: str = "conversation"    # conversation / claude / auto / user
    conflicts_with: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    mentions: list = field(default_factory=list)   # distinct days (YYYY-MM-DD) it was stated
    kind: str = "fact"
    scope: str = GLOBAL
    slot: str | None = None
    slot_value: str | None = None
    uses: int = 0                   # times recalled
    locked: bool = False            # locked by the user: never fades, demoted, merged or auto-deleted
    review: str | None = None       # "persona"/"directive": tries to steer Claude, waits for the user's OK

    def half_life(self) -> float:
        base = HALF_LIFE.get(self.tier, 0)
        days = max(1, len(self.mentions))
        return base * (1 + STABILITY_GAIN * (days - 1)) * (0.5 + self.importance)

    def decay(self, now: float) -> None:
        if self.locked:
            self.strength = 1.0
            return
        hl = self.half_life()
        if hl:
            self.strength = 0.5 ** (max(0.0, now - self.last_seen) / hl)

    def touch(self, now: float) -> None:
        """Looked up: stays fresh, but does NOT count as being said again."""
        self.uses += 1
        self.strength = 1.0
        self.last_seen = now

    def reinforce(self, now: float, confidence_boost: float = 0.0) -> bool:
        """Stated again. Counts once per day. Returns True if it was a new day."""
        self.strength = 1.0
        self.last_seen = now
        d = _day(now)
        new = d not in self.mentions
        if new:
            self.mentions.append(d)
            self.confidence = min(1.0, self.confidence + confidence_boost)
        self.hits = len(self.mentions)
        return new


# ---------------------------------------------------------------- store
class TieredMemory:
    def __init__(self, path: str | Path | None = None, clock=time.time, scope: str = GLOBAL):
        self.path = Path(path) if path else None
        self.clock = clock
        self.scope = scope or GLOBAL       # current project; used for recall ranking
        self.items: list[Memory] = []
        self.vectors = None                # optional embed.VectorCache for meaning-based matching
        self.never: list[str] = []         # never-save rules (topics, words or phrases)
        self.never_sem = NEVER_SEM         # meaning-match threshold for rules (0 = words only)
        self.encode = None                 # optional text -> unit vector function
        if self.path and self.path.exists():
            self.load()

    # ------------------------------------------------------------- privacy
    def blocked_by(self, text: str) -> str | None:
        """The never-save rule this text falls under, if any."""
        if not self.never or not text:
            return None
        for rule in self.never:
            if rule_matches(rule, text):
                return rule
        if self.encode and self.never_sem:
            try:
                from embed import cosine
                v = self.encode(text)
                for rule in self.never:
                    if cosine(v, self.encode(rule)) >= self.never_sem:
                        return rule
            except Exception:
                pass
        return None

    def matching(self, rule: str) -> list[Memory]:
        """Stored memories (any tier) that a rule would cover."""
        saved, self.never = self.never, [rule]
        try:
            return [m for m in self.items if self.blocked_by(m.text)]
        finally:
            self.never = saved

    def lock(self, memory_id: str, locked: bool = True) -> Memory | None:
        """Lock (pin) a memory so it never fades or gets changed by automatic upkeep."""
        m = self.get(memory_id)
        if not m or m.tier == SHORT:
            return None
        m.locked = bool(locked)
        if locked:
            m.review = None                       # the user looked at it and kept it
            m.strength = 1.0
            m.confidence = max(m.confidence, 0.9)
            if m.tier == GREY:
                m.tier = MEDIUM
                if m.conflicts_with and (r := self.get(m.conflicts_with)) and not r.locked:
                    r.tier, r.conflicts_with = GREY, m.id
                    r.confidence = min(r.confidence, CONFIDENT - 0.1)
                m.conflicts_with = None
        return m

    # ------------------------------------------------------------- writing
    def hear(self, speaker: str, text: str) -> Memory | None:
        """Log a raw conversation line into short-term memory (skipped if it's never-save)."""
        if self.blocked_by(text):
            return None
        now = self.clock()
        m = Memory(text=f"{speaker}: {text}", tier=SHORT, subject=speaker, importance=0.2,
                   confidence=1.0, created=now, last_seen=now, mentions=[_day(now)],
                   scope=self.scope)
        self.items.append(m)
        shorts = [i for i in self.items if i.tier == SHORT]
        for old in shorts[:-SHORT_SIZE]:
            self.items.remove(old)
        return m

    def remember(self, text: str, subject: str = "", importance: float | None = None,
                 confidence: float = 0.8, source: str = "conversation",
                 kind: str | None = None, scope: str | None = None) -> Memory:
        """Store a fact. Merges with the same fact, routes guesses/conflicts to grey.
        Raises Blocked if it matches a never-save rule."""
        now = self.clock()
        text = " ".join(text.split())
        if (rule := self.blocked_by(text)):
            raise Blocked(rule)
        kind = kind if kind in KINDS else guess_kind(text)
        if importance is None:
            importance = KIND_IMPORTANCE[kind]
        scope = norm_scope(scope)
        slot, value = detect_slot(text)

        # 1. Same fact already known? Count a mention instead of duplicating.
        same = self._find_same(text, subject, slot, value)
        if same:
            boost = 0.2 if same.tier == GREY else 0.05
            if same.kind == "progress" and kind == "progress" and not same.locked:
                same.text, same.source = text, source     # progress: the newest wording is the truth
            elif not same.locked and source != "auto" and (confidence > same.confidence or same.source == "auto"):
                same.text, same.source = text, source     # keep the cleaner/surer wording
            same.reinforce(now, confidence_boost=boost)
            if source != "auto":
                same.confidence = max(same.confidence, confidence)
            same.importance = max(same.importance, importance)
            if same.kind == "fact" and kind != "fact":
                same.kind = kind
            return same

        m = Memory(text=text, tier=MEDIUM, subject=subject, importance=importance,
                   confidence=confidence, source=source, created=now, last_seen=now,
                   mentions=[_day(now)], kind=kind, scope=scope, slot=slot, slot_value=value)

        # 2. Lines that try to steer Claude wait in grey until the user OKs them.
        if source != "user" and (cls := steering(text)):
            m.tier, m.review = GREY, cls
            m.confidence = min(confidence, 0.5)
            self.items.append(m)
            return m

        # 3. Contradicts something? The new claim waits in grey, the old one is questioned.
        #    (Progress notes don't contradict: newer progress simply supersedes older.)
        rival = None if kind == "progress" else self._find_rival(m)
        if rival:
            m.tier = GREY
            m.conflicts_with = rival.id
            if rival.tier == MEDIUM and not rival.locked:
                rival.confidence *= 0.85
        elif confidence < CONFIDENT:
            m.tier = GREY

        self.items.append(m)
        return m

    def update(self, memory_id: str, text: str) -> Memory | None:
        """Reword a memory (e.g. user corrected a detail)."""
        m = self.get(memory_id)
        if m:
            m.text = " ".join(text.split())
            m.slot, m.slot_value = detect_slot(m.text)
            m.reinforce(self.clock())
        return m

    def confirm(self, memory_id: str, by_user: bool = False) -> Memory | None:
        """Explicit confirmation (the user said 'yes, that's right'). by_user = the user did it
        themselves (app/viewer). Only that clears a 'persona' flag; Claude saying 'the user
        confirmed' is enough for a plain directive."""
        m = self.get(memory_id)
        if m:
            if m.review == "persona" and not by_user:
                return m
            m.review = None
            if by_user:
                m.source = "user"
            m.reinforce(self.clock())
            m.confidence = min(1.0, max(m.confidence, CONFIDENT) + 0.3)
            if m.source == "auto":
                m.source = "user"
            self.consolidate(save=False)
        return m

    def deny(self, memory_id: str, force: bool = False) -> Memory | None:
        """Explicit denial: drop it, and restore its rival if it had one.
        A locked memory is only removed with force=True (the user deleting it themselves)."""
        m = self.get(memory_id)
        if not m or (m.locked and not force):
            return None
        if m.conflicts_with and (rival := self.get(m.conflicts_with)):
            rival.confidence = min(1.0, rival.confidence + 0.2)
        for other in self.items:                 # anything waiting on it is now unopposed
            if other.conflicts_with == m.id:
                other.conflicts_with = None
                other.confidence = max(other.confidence, CONFIDENT)
        self.items.remove(m)
        return m

    def merge(self, ids: list[str], text: str | None = None) -> Memory | None:
        """Fold several memories into one, keeping all their history."""
        group = [m for i in ids if (m := self.get(i)) and m.tier != SHORT and not m.locked]
        if len(group) < 2 and not (group and text):
            return group[0] if group else None
        rank = {LONG: 3, MEDIUM: 2, GREY: 1}
        keep = max(group, key=lambda m: (rank.get(m.tier, 0), m.confidence, len(m.mentions)))
        for m in group:
            if m is keep:
                continue
            keep.mentions = sorted(set(keep.mentions) | set(m.mentions))
            keep.importance = max(keep.importance, m.importance)
            keep.confidence = max(keep.confidence, m.confidence)
            keep.created = min(keep.created, m.created)
            keep.last_seen = max(keep.last_seen, m.last_seen)
            keep.uses += m.uses
            if m.scope == GLOBAL:
                keep.scope = GLOBAL
            for other in self.items:
                if other.conflicts_with == m.id:
                    other.conflicts_with = keep.id
            self.items.remove(m)
        if keep.conflicts_with in ids:
            keep.conflicts_with = None
        if text:
            keep.text = " ".join(text.split())
            keep.slot, keep.slot_value = detect_slot(keep.text)
        keep.hits = len(keep.mentions)
        return keep

    def flag_conflict(self, old_id: str, new_id: str) -> bool:
        """Mark two memories as contradicting: the newer one waits in grey."""
        a, b = self.get(old_id), self.get(new_id)
        if not a or not b or a is b:
            return False
        older, newer = sorted((a, b), key=lambda m: m.created)
        if newer.locked:
            if older.locked:
                return False
            older, newer = newer, older          # a locked memory always wins
        newer.tier = GREY
        newer.conflicts_with = older.id
        newer.confidence = min(newer.confidence, CONFIDENT - 0.05)
        return True

    def find_duplicates(self) -> list[list[str]]:
        """Groups of memories that say the same thing (same polarity, scope and slot value)."""
        pool = [m for m in self.items if m.tier != SHORT and not m.locked]
        groups, used = [], set()
        for i, a in enumerate(pool):
            if a.id in used:
                continue
            group = [a.id]
            for b in pool[i + 1:]:
                if b.id in used or negated(a.text) != negated(b.text) or a.scope != b.scope:
                    continue
                if a.slot and b.slot == a.slot and a.slot_value != b.slot_value:
                    continue
                if a.conflicts_with == b.id or b.conflicts_with == a.id:
                    continue
                same = similarity(a.text, b.text) >= 0.75
                if not same and self.encode:
                    same = self.semantic(a.text, b) >= SEM_SAME + 0.03
                if same:
                    group.append(b.id)
                    used.add(b.id)
            if len(group) > 1:
                used.add(a.id)
                groups.append(group)
        return groups

    # ------------------------------------------------------------- upkeep
    def consolidate(self, save: bool = True) -> dict:
        """Decay, promote, demote and forget."""
        now = self.clock()
        report = {"to_long": [], "to_medium": [], "to_grey": [], "forgotten": []}
        for m in self.items:
            m.decay(now)

        for m in list(self.items):
            if m.review and m.tier in (MEDIUM, LONG) and not m.locked:
                m.tier = GREY                     # unchecked steering text never sits in trusted tiers
                m.confidence = min(m.confidence, 0.5)
                report["to_grey"].append(m.text)
            if m.locked:
                if m.tier == MEDIUM and len(m.mentions) >= PROMOTE_DAYS:
                    m.tier = LONG
                    report["to_long"].append(m.text)
                continue
            if m.tier == MEDIUM:
                score = (m.importance + m.confidence) / 2
                if len(m.mentions) >= PROMOTE_DAYS and score >= PROMOTE_SCORE:
                    m.tier = LONG
                    report["to_long"].append(m.text)
                elif m.confidence < CONFIDENT:
                    m.tier = GREY
                    report["to_grey"].append(m.text)
                elif m.strength < FORGET_AT:
                    self.items.remove(m)
                    report["forgotten"].append(m.text)

            elif m.tier == LONG and m.confidence < CONFIDENT - 0.1:
                m.tier = GREY
                report["to_grey"].append(m.text)

            elif m.tier == GREY:
                rival = self.get(m.conflicts_with) if m.conflicts_with else None
                if m.confidence >= CONFIDENT and not m.review and (not rival or (m.confidence > rival.confidence
                                                                 and not rival.locked)):
                    m.tier = MEDIUM
                    report["to_medium"].append(m.text)
                    if rival:                      # the newer claim wins
                        rival.tier = GREY
                        rival.conflicts_with = m.id
                        rival.confidence = min(rival.confidence, CONFIDENT - 0.1)
                        rival.last_seen = now
                        m.conflicts_with = None
                        report["to_grey"].append(rival.text)
                elif now - m.last_seen > GREY_TTL:
                    self.items.remove(m)
                    report["forgotten"].append(m.text)
                    for other in self.items:
                        if other.conflicts_with == m.id:
                            other.conflicts_with = None

        # Progress notes go stale: keep only the newest few per project.
        by_scope: dict[str, list[Memory]] = {}
        for m in self.items:
            if m.kind == "progress" and m.tier != SHORT and not m.locked:
                by_scope.setdefault(m.scope, []).append(m)
        for notes in by_scope.values():
            notes.sort(key=lambda m: m.last_seen, reverse=True)
            for m in notes[PROGRESS_KEEP:]:
                self.items.remove(m)
                report["forgotten"].append(m.text)

        if save and self.path:
            self.save()
        return report

    def project(self, scope: str | None = None) -> dict[str, list[Memory]]:
        """A project's own memories grouped by kind (decision / location / progress / project)."""
        scope = scope or self.scope
        out = {k: [] for k in PROJECT_KINDS}
        for m in self.items:
            if m.scope == scope and m.kind in out and m.tier in (LONG, MEDIUM, GREY):
                out[m.kind].append(m)
        for k, items in out.items():
            items.sort(key=lambda m: (m.tier != GREY, m.last_seen if k == "progress" else m.importance,
                                      m.last_seen), reverse=True)
        return out

    def projects(self) -> list[str]:
        return sorted({m.scope for m in self.items if m.scope != GLOBAL and m.tier != SHORT})

    # ------------------------------------------------------------- meaning
    def _vec(self, m: Memory):
        return self.vectors.vector(m.id, m.text) if self.vectors else None

    def semantic(self, a_text: str, m: Memory, a_vec=None) -> float:
        """Cosine similarity of meaning (0 if no model)."""
        if not self.encode:
            return 0.0
        a_vec = a_vec or self.encode(a_text)
        b_vec = self._vec(m)
        if not a_vec or not b_vec:
            return 0.0
        return sum(x * y for x, y in zip(a_vec, b_vec))

    # ------------------------------------------------------------- reading
    def recall(self, query: str, k: int = 5, reinforce: bool = True,
               tiers=(SHORT, MEDIUM, LONG, GREY), min_score: float = 0.0) -> list[Memory]:
        """Rank memories for a query: BM25 over words + trigram similarity, weighted by
        tier, strength, confidence, importance and project scope."""
        now = self.clock()
        pool = [m for m in self.items if m.tier in tiers]
        if not pool:
            return []
        q = tokens(query)
        qtri = _trigrams(query)
        docs = [tokens(m.text) for m in pool]
        n = len(docs)
        avgdl = sum(len(d) for d in docs) / n or 1
        df = Counter(w for d in docs for w in set(d))
        qlow = query.lower()
        qvec = self.encode(query) if self.encode else None
        scored = []
        for m, d in zip(pool, docs):
            tf = Counter(d)
            bm25 = 0.0
            for w in set(q):
                if w in tf:
                    idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                    bm25 += idf * tf[w] * 2.2 / (tf[w] + 1.2 * (0.25 + 0.75 * len(d) / avgdl))
            tri = _cos(qtri, _trigrams(m.text))
            sem = self.semantic(query, m, qvec) if qvec else 0.0
            if bm25 == 0 and tri < 0.3 and sem < SEM_RELATED:
                continue                         # no shared word, spelling or meaning
            rel = bm25 / (1 + bm25) + 0.6 * tri + 1.5 * max(0.0, sem - SEM_FLOOR)
            if m.subject and m.subject.lower() in qlow:
                rel += 0.1
            if rel <= 0.12:
                continue
            scope_w = 1.0 if m.scope in (GLOBAL, self.scope) else 0.5
            score = (rel * TIER_WEIGHT[m.tier] * scope_w * (0.6 + 0.4 * m.strength)
                     * (0.5 + 0.5 * m.confidence) * (0.7 + 0.3 * m.importance))
            if score >= min_score:
                scored.append((score, m))
        if scored:                               # drop weak tail matches far below the best one
            top = max(sc for sc, _ in scored)
            scored = [(sc, m) for sc, m in scored if sc >= 0.45 * top]
        scored.sort(key=lambda s: s[0], reverse=True)
        out = [m for _, m in scored[:k]]
        if reinforce:
            for m in out:
                if m.tier in (MEDIUM, LONG):
                    m.touch(now)
        return out

    def ranked(self, tier: str, limit: int, scope: str | None = None) -> list[Memory]:
        """Most useful memories in a tier for the current scope."""
        scope = scope or self.scope
        items = [m for m in self.items if m.tier == tier and m.scope in (GLOBAL, scope)]
        items.sort(key=lambda m: (m.kind == "instruction", m.importance * (0.5 + 0.5 * m.strength)
                                  * m.confidence, m.last_seen), reverse=True)
        return items[:limit]

    def context(self, query: str = "", k: int = 8) -> str:
        """Text block to paste into an LLM prompt."""
        lines = []
        rules = [m for m in self.items if m.kind == "instruction" and m.tier in (MEDIUM, LONG)]
        if rules:
            lines.append("How the user wants you to behave:")
            lines += [f"- {m.text}" for m in rules[:k]]
        longs = [m for m in self.ranked(LONG, k) if m.kind != "instruction"]
        if longs:
            lines.append("Things you know for sure:")
            lines += [f"- {m.text}" for m in longs]
        if query:
            rel = [m for m in self.recall(query, k=k, tiers=(MEDIUM,)) if m.kind != "instruction"]
            if rel:
                lines.append("Relevant recent memories:")
                lines += [f"- {m.text}" for m in rel]
            grey = self.recall(query, k=3, reinforce=False, tiers=(GREY,))
            if grey:
                lines.append("Unsure about (ask or hedge, don't state as fact):")
                lines += [f"- {m.text} (confidence {m.confidence:.0%})" for m in grey]
        shorts = [m for m in self.items if m.tier == SHORT][-6:]
        if shorts:
            lines.append("Recent conversation:")
            lines += [f"  {m.text}" for m in shorts]
        return "\n".join(lines)

    def get(self, memory_id: str | None) -> Memory | None:
        return next((m for m in self.items if m.id == memory_id), None)

    def tier(self, name: str) -> list[Memory]:
        return [m for m in self.items if m.tier == name]

    def stats(self) -> dict:
        c = Counter(m.tier for m in self.items)
        out = {t: c.get(t, 0) for t in TIERS}
        out["kinds"] = dict(Counter(m.kind for m in self.items if m.tier != SHORT))
        out["scopes"] = dict(Counter(m.scope for m in self.items if m.tier != SHORT))
        return out

    def end_session(self, keep_short: int = 0) -> dict:
        """Clear short-term (optionally keep the last few lines) and consolidate."""
        shorts = [m for m in self.items if m.tier == SHORT]
        keep = set(id(m) for m in shorts[-keep_short:]) if keep_short else set()
        self.items = [m for m in self.items if m.tier != SHORT or id(m) in keep]
        return self.consolidate()

    # ------------------------------------------------------------- storage
    def save(self) -> None:
        if not self.path:
            return
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "items": [asdict(m) for m in self.items]},
                                  indent=1, ensure_ascii=False), encoding="utf-8")
        for attempt in range(20):           # atomic: never leaves a half-written file
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:         # Windows: file briefly held by a reader/antivirus
                time.sleep(0.05)
        os.replace(tmp, self.path)

    def load(self) -> None:
        raw = json.loads(self.path.read_text(encoding="utf-8") or "[]")
        rows = raw["items"] if isinstance(raw, dict) else raw      # v0.x files were a bare list
        known = set(Memory.__dataclass_fields__)
        self.items = []
        for d in rows:
            m = Memory(**{k: v for k, v in d.items() if k in known})
            m.scope = norm_scope(m.scope)           # e.g. "all" typed in the viewer meant global
            if not m.mentions:              # v0.1 counted lookups as mentions: reset
                m.mentions = [_day(m.created)]
                m.hits = 1
                if m.tier == LONG:
                    m.tier = MEDIUM
            if "review" not in d and m.tier != SHORT and not m.locked and m.source != "user":
                m.review = steering(m.text)             # upgrade from v2.2: check old memories once
            if "kind" not in d and m.tier != SHORT:     # upgrade from v0.x
                m.kind = guess_kind(m.text)
                m.slot, m.slot_value = detect_slot(m.text)
            self.items.append(m)

    # ------------------------------------------------------------- helpers
    def _comparable(self, m: Memory, subject: str) -> bool:
        return m.tier != SHORT and not (subject and m.subject and m.subject.lower() != subject.lower())

    def _find_same(self, text, subject, slot, value) -> Memory | None:
        neg = negated(text)
        vec = self.encode(text) if self.encode else None
        best, best_s = None, SAME_FACT
        for m in self.items:
            if not self._comparable(m, subject) or negated(m.text) != neg:
                continue
            if slot and m.slot == slot:
                if m.slot_value and value and similarity(m.slot_value, value) >= 0.6:
                    return m
                continue                         # same slot, different value: not the same
            s = similarity(text, m.text)
            if self.encode and s < best_s:
                if self.semantic(text, m, vec) >= SEM_SAME:
                    s = max(s, SAME_FACT + 0.01)
            wa, wb = set(tokens(text)), set(tokens(m.text))
            if min(len(wa), len(wb)) >= 2 and (wa <= wb or wb <= wa):
                s = max(s, 0.95)                 # one is a shorter version of the other
            if s >= best_s:
                best, best_s = m, s
        return best

    def _find_rival(self, new: Memory) -> Memory | None:
        best, best_s = None, 0.0
        for m in self.items:
            if m.tier not in (MEDIUM, LONG) or not self._comparable(m, new.subject):
                continue
            if new.slot and m.slot == new.slot and m.scope == new.scope:
                return m                         # same single-valued slot, different value
            if negated(m.text) != negated(new.text):
                # "likes coffee" vs "does not like coffee": compare without the negation words
                a = " ".join(w for w in _WORD.findall(_fold(m.text)) if w not in _NEG)
                b = " ".join(w for w in _WORD.findall(_fold(new.text)) if w not in _NEG)
                s = similarity(a, b)
                if s >= 0.5 and s > best_s:
                    best, best_s = m, s
        return best

    def dump(self) -> str:
        out = []
        for t in TIERS:
            items = self.tier(t)
            out.append(f"[{t.upper()}] ({len(items)})")
            for m in items:
                out.append(f"  {'[locked] ' if m.locked else ''}{m.text}  | {m.kind} conf {m.confidence:.2f} str {m.strength:.2f} "
                           f"days {len(m.mentions)}" + (f" scope {m.scope}" if m.scope != GLOBAL else ""))
        return "\n".join(out)
