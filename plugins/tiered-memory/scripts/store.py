"""Shared plumbing: file locations, config, state, a file lock, and loading memory
with meaning-based matching switched on when the model is downloaded."""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tiered_memory import GLOBAL, TieredMemory  # noqa: E402

LOCK_WAIT = 5.0      # seconds to wait for the lock
LOCK_STALE = 15.0    # a lock older than this is from a crashed process

DEFAULT_CONFIG = {
    "ai_extract": True,         # let a background Claude pick facts from chats
    "ai_model": "haiku",        # model for background extraction and cleanup
    "extract_every": 6,         # run extraction after this many user messages
    "regex_autonote": "auto",   # "auto" = only when AI extraction isn't available; true/false
    "cleanup_hours": 20,        # daily cleanup: at most once per this many hours
    "claude_path": "",          # leave empty to find `claude` on PATH
    "skip_entrypoints": [],     # session types (CLAUDE_CODE_ENTRYPOINT) to never learn from
    "embed_model": "",          # Model2Vec model for meaning search; empty = recommended default
    "never_save_meaning": 0.5,  # how close in meaning text must be to a never-save topic (0 = words only)
    "paused": False,            # True = save nothing from any chat (memories are still shown)
    "dreaming": True,           # nightly pass that looks for insights (they stay unsure until confirmed)
    "voice_model": "base",      # local Whisper model for voice notes (tiny/base/small/medium)
    "ui_theme": "light",        # Memory app look: light, dark, terracotta, pine, violet-dusk
    "whisper_cmd": "",          # optional whisper command line tool, if not using the Python package
    "mood_tracking": True,      # notice mood/energy patterns (they stay unsure until the user confirms)
}


def data_dir() -> Path:
    custom = os.environ.get("TIERED_MEMORY_FILE")
    d = Path(custom).parent if custom else Path.home() / ".claude" / "tiered-memory"
    d.mkdir(parents=True, exist_ok=True)
    return d


def memory_path() -> Path:
    # Kept outside the plugin folder so it survives plugin updates and reinstalls.
    custom = os.environ.get("TIERED_MEMORY_FILE")
    return Path(custom) if custom else data_dir() / "memory.json"


def config() -> dict:
    p = data_dir() / "config.json"
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(json.loads(p.read_text(encoding="utf-8")))
    except FileNotFoundError:
        p.write_text(json.dumps(DEFAULT_CONFIG, indent=2), encoding="utf-8")
    except Exception:
        pass
    return cfg


def disabled() -> bool:
    """Set by our own background Claude runs so they never write memories about themselves."""
    return os.environ.get("TIERED_MEMORY_DISABLE") == "1"


def line_count(path: str | None) -> int:
    try:
        with open(path or "", "rb") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def is_private(session_id: str) -> bool:
    """Forget mode: this chat (or every chat, when memory is paused) saves nothing."""
    if config().get("paused"):
        return True
    try:
        s = json.loads(_state_path().read_text(encoding="utf-8"))
        return bool(s.get("sessions", {}).get(str(session_id), {}).get("private"))
    except Exception:
        return False


def set_private(session_id: str, on: bool, transcript: str | None = None) -> dict:
    """Turn forget mode on/off for one chat. Lines written while private are never read later."""
    with state() as st:
        sess = st.setdefault("sessions", {}).setdefault(str(session_id), {})
        transcript = transcript or sess.get("transcript")
        if transcript:
            sess["transcript"] = transcript
        if on:
            if not sess.get("private"):          # already private: keep where it started
                sess["private_from"] = line_count(transcript)
            sess["private"] = True
        else:
            sess["private"] = False
            sess["extracted_line"] = max(sess.get("extracted_line", 0), line_count(transcript))
            sess["pending"] = 0
        sess["t"] = time.time()
        out = dict(sess)
    log("private_mode", session=str(session_id)[:8], on=on)
    return out


def project_scope(cwd: str | None = None) -> str:
    """A short, stable key for the current project (its folder name)."""
    d = cwd or os.environ.get("CLAUDE_PROJECT_DIR") or ""
    if not d:
        return GLOBAL
    p = Path(d)
    try:
        if p.resolve() == Path.home().resolve():
            return GLOBAL
    except OSError:
        pass
    name = re.sub(r"[^\w.-]+", "-", p.name.lower()).strip("-")
    return name or GLOBAL


@contextlib.contextmanager
def file_lock(path: Path, wait: float = LOCK_WAIT):
    lock = path.with_suffix(path.suffix + ".lock")
    start = time.time()
    fd = None
    while fd is None:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.time() - start > wait:
                break            # give up waiting; better a rare lost write than a hang
            time.sleep(0.05)
    try:
        yield fd is not None
    finally:
        if fd is not None:
            os.close(fd)
            with contextlib.suppress(FileNotFoundError):
                lock.unlink()


_HINTS = {"live": ("home", "country", "city"), "living": ("home", "country", "city"),
          "hometown": ("home", "country", "city"), "home": ("country", "city"),
          "pet": ("cat", "dog"), "pets": ("cat", "dog"), "game": ("project",), "project": ("game", "app"),
          "language": ("python", "programming"), "colour": ("color",), "job": ("work",),
          "asun": ("live", "home", "country"), "lemmikki": ("pet", "cat", "dog"),
          "from": ("home", "country", "city"), "where": ("place",),
          "godot": ("game",), "unity": ("game",), "roblox": ("game",), "building": ("project",),
          "making": ("project",), "cat": ("pet",), "dog": ("pet",), "drink": ("drinks",),
          "drinks": ("drink",), "tea": ("drink",), "coffee": ("drink",)}


def _attach_meaning(mem: TieredMemory) -> None:
    try:
        import embed
        e = embed.get()
    except Exception:
        e = None
    if not e:
        return
    cache: dict[str, list] = {}

    from tiered_memory import _STOP, _WORD, _fold

    def encode(text: str):
        # Static embeddings average word vectors, so filler words ("user", "is", "the")
        # drown out meaning. Embed only the content words, plus a few hints for
        # everyday question words that word vectors don't link on their own.
        if text not in cache:
            raw = _WORD.findall(_fold(text))
            words = [w for w in raw if w not in _STOP]
            words += [x for w in raw for x in _HINTS.get(w, ())]
            cache[text] = e.encode(" ".join(words) or text)
        return cache[text]

    mem.encode = encode
    mem.vectors = embed.VectorCache(memory_path(), encode)


# ---------------------------------------------------------------- privacy rules
def privacy_path() -> Path:
    return data_dir() / "privacy.json"


def never_rules() -> list[dict]:
    """[{"id", "text", "created"}] - topics, words or phrases that must never be saved."""
    try:
        rules = json.loads(privacy_path().read_text(encoding="utf-8")).get("never_save", [])
        return [r for r in rules if isinstance(r, dict) and str(r.get("text", "")).strip()]
    except Exception:
        return []


def _save_rules(rules: list[dict]) -> None:
    p = privacy_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"never_save": rules}, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)


def add_never_rule(text: str) -> dict:
    text = " ".join(str(text).split())[:200]
    if not text:
        raise ValueError("empty rule")
    with file_lock(privacy_path()):
        rules = never_rules()
        for r in rules:
            if r["text"].lower() == text.lower():
                return r
        import uuid
        r = {"id": uuid.uuid4().hex[:6], "text": text, "created": time.strftime("%Y-%m-%d")}
        rules.append(r)
        _save_rules(rules)
    log("never_save_added", rule=text)
    return r


def remove_never_rule(rule_id_or_text: str) -> bool:
    key = str(rule_id_or_text).strip().lower()
    with file_lock(privacy_path()):
        rules = never_rules()
        keep = [r for r in rules if r["id"] != key and r["text"].lower() != key]
        if len(keep) == len(rules):
            return False
        _save_rules(keep)
    log("never_save_removed", rule=key)
    return True


def _apply_privacy(mem: TieredMemory) -> None:
    mem.never = [r["text"] for r in never_rules()]
    try:
        mem.never_sem = float(config().get("never_save_meaning", 0.5))
    except (TypeError, ValueError):
        pass


@contextlib.contextmanager
def memory(scope: str | None = None, write: bool = True, meaning: bool = True):
    """Load, let the caller change it, save. Holds the lock the whole time."""
    path = memory_path()
    with file_lock(path):
        mem = TieredMemory(path, scope=scope or GLOBAL)
        _apply_privacy(mem)
        if meaning:
            _attach_meaning(mem)
        yield mem
        if write:
            mem.save()
        if mem.vectors:
            mem.vectors.prune(m.id for m in mem.items)
            mem.vectors.save()


def open_memory(scope: str | None = None) -> TieredMemory:
    """Read-only snapshot (no lock). Use memory() to change things."""
    mem = TieredMemory(memory_path(), scope=scope or GLOBAL)
    _apply_privacy(mem)
    return mem


# ---------------------------------------------------------------- small state file
def _state_path() -> Path:
    return data_dir() / "state.json"


@contextlib.contextmanager
def state():
    p = _state_path()
    with file_lock(p):
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            s = {}
        yield s
        # keep only the 50 most recent sessions
        sess = s.get("sessions", {})
        if len(sess) > 50:
            for k in sorted(sess, key=lambda k: sess[k].get("t", 0))[:-50]:
                del sess[k]
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=1), encoding="utf-8")
        os.replace(tmp, p)


def log(event: str, **data) -> None:
    """Append a line to activity.log (rotated at ~500 KB)."""
    p = data_dir() / "activity.log"
    try:
        if p.exists() and p.stat().st_size > 500_000:
            os.replace(p, p.with_suffix(".old.log"))
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "event": event, **data},
                               ensure_ascii=False) + "\n")
    except Exception:
        pass
