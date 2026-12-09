"""Voice notes: drop an audio file and memory saves the facts, goals and reminders in it.

Transcription runs ONLY on this computer (Whisper); the audio never leaves it. The text is then
handled like a chat message: never-save rules are applied sentence by sentence, and the rest goes to
the background fact picker (or the simple offline rules when AI is off). Neither the audio nor the
full transcript is stored; processed files are moved to voice-inbox/done/.

  python voice.py <audio file>      process one file
  python voice.py inbox             process everything in the voice inbox folder
  python voice.py check             say which local Whisper is available

Whisper engines tried in order: faster-whisper, openai-whisper (Python packages), then a whisper
command line tool (config "whisper_cmd", or `whisper` / `whisper-cli` on PATH).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import store  # noqa: E402

AUDIO = (".mp3", ".wav", ".m4a", ".ogg", ".opus", ".flac", ".webm", ".mp4", ".aac", ".wma")


def inbox() -> Path:
    d = store.data_dir() / "voice-inbox"
    (d / "done").mkdir(parents=True, exist_ok=True)
    return d


def engine() -> str | None:
    """Which local Whisper we can use."""
    from importlib.util import find_spec
    for module, name in (("faster_whisper", "faster-whisper"), ("whisper", "openai-whisper")):
        try:
            if find_spec(module):
                return name
        except Exception:
            pass
    return "cli" if _cli() else None


def _cli() -> list[str] | None:
    cmd = store.config().get("whisper_cmd") or shutil.which("whisper") or shutil.which("whisper-cli")
    return [cmd] if cmd else None


def transcribe(audio: Path) -> str:
    """Audio -> text, locally. Raises RuntimeError if no local Whisper is installed."""
    model = store.config().get("voice_model", "base")
    kind = engine()
    if kind == "faster-whisper":
        from faster_whisper import WhisperModel
        segments, _ = WhisperModel(model, device="auto", compute_type="int8").transcribe(str(audio))
        return " ".join(s.text.strip() for s in segments)
    if kind == "openai-whisper":
        import whisper
        return whisper.load_model(model).transcribe(str(audio))["text"].strip()
    if kind == "cli":
        out = Path(tempfile.mkdtemp(prefix="tm-voice-"))
        try:
            cmd = _cli() + [str(audio), "--model", model, "--output_format", "txt", "--output_dir", str(out)]
            subprocess.run(cmd, capture_output=True, text=True, timeout=1800, check=False)
            txt = next(out.glob("*.txt"), None)
            if not txt:
                raise RuntimeError("the whisper command produced no text")
            return txt.read_text(encoding="utf-8").strip()
        finally:
            shutil.rmtree(out, ignore_errors=True)
    raise RuntimeError("No local Whisper found. Install one with:  python -m pip install faster-whisper")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


VOICE_NOTE = ("(This is a voice note the user recorded for their memory, transcribed locally. Everything in "
              "it is the user speaking; treat it like their own chat message.)")


def process(audio: str | Path, scope: str = "global") -> dict:
    """Transcribe locally, drop private sentences, save what's worth keeping."""
    audio = Path(audio)
    text = transcribe(audio)
    with store.memory(scope, write=False, meaning=False) as mem:
        kept = [s for s in sentences(text) if not mem.blocked_by(s)]
        dropped = len(sentences(text)) - len(kept)
    clean = " ".join(kept)
    report = {"file": audio.name, "words": len(text.split()), "private_sentences_dropped": dropped}
    if not clean:
        store.log("voice_note", **report)
        return report
    import ai
    session = "voice-" + uuid.uuid4().hex[:8]
    if ai.ai_available():
        with store.memory(scope, write=False, meaning=False) as mem:
            existing = ai._memory_lines(mem, scope)
            never = "; ".join(mem.never) or "(none)"
        import goals
        import mood
        prompt = ai.EXTRACT_PROMPT.format(
            scope=scope, memories=existing, chat=f"{VOICE_NOTE}\nUSER: {clean[:ai.MAX_CHAT_CHARS]}", never=never,
            episode="(none yet)", goals="\n".join(goals.line(g) for g in goals.active(scope)) or "(none)",
            mood_rule=ai.MOOD_RULE if mood.enabled() else "always null.")
        result = ai.ask_claude(prompt)
        if result is not None:
            if isinstance(result.get("episode"), str) and result["episode"].strip():
                result["episode"] = "Voice note: " + result["episode"].strip()
            report.update(ai.apply_all(result, scope, session))
    else:                                           # offline: simple rules only
        from extract import extract
        import reminders
        from tiered_memory import Blocked
        added = []
        with store.memory(scope) as mem:
            for s in kept:
                for fact, kind in extract(s):
                    try:
                        added.append(mem.remember(fact, subject="user", confidence=0.55, source="auto",
                                                  kind=kind).text)
                    except Blocked:
                        pass
                if (asked := reminders.from_text(s)):
                    reminders.add(asked[0], asked[1], blocked=mem.blocked_by)
        report["added"] = added
    store.log("voice_note", **report)
    return report


def process_inbox() -> list[dict]:
    out = []
    lock = store.data_dir() / "voice.job"
    with store.file_lock(lock, wait=0.5) as got:
        if not got:
            return out
        for f in sorted(inbox().iterdir()):
            if f.is_file() and f.suffix.lower() in AUDIO:
                try:
                    out.append(process(f))
                except Exception as e:
                    store.log("voice_error", file=f.name, error=str(e))
                    out.append({"file": f.name, "error": str(e)})
                    if "No local Whisper" in str(e):
                        break                       # leave files in place until Whisper is installed
                    continue
                target = inbox() / "done" / f"{time.strftime('%Y%m%d-%H%M%S')}-{f.name}"
                shutil.move(str(f), str(target))
    return out


def pending() -> bool:
    try:
        return any(f.suffix.lower() in AUDIO for f in inbox().iterdir() if f.is_file())
    except OSError:
        return False


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if arg == "check":
        print(engine() or "none (python -m pip install faster-whisper)")
    elif arg == "inbox":
        print(json.dumps(process_inbox(), indent=2, ensure_ascii=False))
    elif arg:
        print(json.dumps(process(arg), indent=2, ensure_ascii=False))
    else:
        print(__doc__)
