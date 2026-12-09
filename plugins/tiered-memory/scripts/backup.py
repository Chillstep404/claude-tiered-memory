"""Export, import and automatic backups of everything tiered memory keeps.

  python backup.py export [file]            write one JSON file (memories, never-save rules, sessions)
  python backup.py import file [--replace]  merge a file in (or replace everything with it)
  python backup.py snapshot                 take a dated backup now (also done by the daily cleanup)
  python backup.py list                     show automatic backups

An export is a single readable JSON file. Imports never bring in anything your never-save
rules cover, and never duplicate a memory you already have.
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import episodes  # noqa: E402
import goals  # noqa: E402
import reminders  # noqa: E402
import store  # noqa: E402
from tiered_memory import SHORT, Memory, similarity  # noqa: E402

FORMAT = "tiered-memory-export"
KEEP_SNAPSHOTS = 7


def export_data() -> dict:
    with store.memory(write=False, meaning=False) as mem:
        items = [asdict(m) for m in mem.items if m.tier != SHORT]
    return {"format": FORMAT, "version": 1, "exported": time.strftime("%Y-%m-%d %H:%M:%S"),
            "memories": items, "never_save": store.never_rules(), "episodes": episodes.load(),
            "reminders": reminders.open_items(), "goals": goals.load()}


def export(path: str | Path | None = None) -> Path:
    if path is None:
        d = store.data_dir() / "exports"
        d.mkdir(exist_ok=True)
        path = d / f"memory-export-{time.strftime('%Y-%m-%d-%H%M')}.json"
    path = Path(path)
    path.write_text(json.dumps(export_data(), indent=1, ensure_ascii=False), encoding="utf-8")
    store.log("export", file=str(path))
    return path


def read_export(path: str | Path) -> dict:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict) and raw.get("format") == FORMAT:
        return raw
    if isinstance(raw, dict) and "items" in raw:          # a plain memory.json works too
        return {"memories": raw["items"], "never_save": [], "episodes": []}
    if isinstance(raw, list):                              # v0.x memory file
        return {"memories": raw, "never_save": [], "episodes": []}
    raise ValueError("Not a tiered-memory export or memory file.")


def import_data(data: dict, replace: bool = False) -> dict:
    """Merge (default) or replace. Returns counts. Takes a snapshot first."""
    snapshot("before-import")
    report = {"memories": 0, "skipped_same": 0, "skipped_private": 0, "rules": 0, "episodes": 0}
    for r in data.get("never_save") or []:
        if isinstance(r, dict) and r.get("text"):
            before = len(store.never_rules())
            store.add_never_rule(r["text"])
            report["rules"] += len(store.never_rules()) - before
    known = set(Memory.__dataclass_fields__)
    with store.memory(meaning=False) as mem:
        if replace:
            mem.items = [m for m in mem.items if m.tier == SHORT]
        ids = {m.id for m in mem.items}
        for d in data.get("memories") or []:
            if not isinstance(d, dict) or not str(d.get("text", "")).strip() or d.get("tier") == SHORT:
                continue
            if mem.blocked_by(d["text"]):
                report["skipped_private"] += 1
                continue
            if d.get("id") in ids or any(m.tier != SHORT and similarity(m.text, d["text"]) >= 0.9
                                         for m in mem.items):
                report["skipped_same"] += 1
                continue
            m = Memory(**{k: v for k, v in d.items() if k in known})
            mem.items.append(m)
            ids.add(m.id)
            report["memories"] += 1
    have = {e.get("session") for e in episodes.load()}
    for e in data.get("episodes") or []:
        if not isinstance(e, dict) or not e.get("summary") or e.get("session") in have:
            continue
        if episodes.upsert(e.get("session") or "", e.get("scope") or "", e["summary"],
                           source=e.get("source", "import"), started=e.get("started"),
                           blocked=lambda t: store.open_memory().blocked_by(t)):
            report["episodes"] += 1
    report["reminders"] = 0
    for r in data.get("reminders") or []:
        if isinstance(r, dict) and r.get("text") and not r.get("done"):
            if reminders.add(r["text"], r.get("due"), scope=r.get("scope") or "",
                             blocked=lambda t: store.open_memory().blocked_by(t)):
                report["reminders"] += 1
    report["goals"] = 0
    have_goals = {g["text"].lower() for g in goals.load()}
    for g in data.get("goals") or []:
        if isinstance(g, dict) and g.get("text") and g["text"].lower() not in have_goals:
            new = goals.add(g["text"], g.get("scope") or "", blocked=lambda t: store.open_memory().blocked_by(t))
            if new:
                for u in g.get("updates") or []:
                    goals.update(new["id"], u.get("note", ""))
                if g.get("status") in ("done", "dropped"):
                    goals.update(new["id"], status=g["status"])
                report["goals"] += 1
    store.log("import", replace=replace, **report)
    return report


# ---------------------------------------------------------------- automatic snapshots
def snapshot_dir() -> Path:
    d = store.data_dir() / "backups"
    d.mkdir(exist_ok=True)
    return d


def snapshot(reason: str = "daily") -> Path | None:
    """Copy memory.json, privacy.json and episodes.json into backups/<date>-<reason>/; keep the newest few."""
    files = [store.memory_path(), store.privacy_path(), episodes.path(), reminders.path(), goals.path(),
             store.data_dir() / "moods.json", store.data_dir() / "dreams.json"]
    if not any(p.exists() for p in files):
        return None
    target = snapshot_dir() / f"{time.strftime('%Y-%m-%d-%H%M%S')}-{reason}"
    n = 1
    while target.exists():
        n += 1
        target = target.with_name(f"{time.strftime('%Y-%m-%d-%H%M%S')}-{reason}-{n}")
    target.mkdir(parents=True, exist_ok=True)
    for p in files:
        if p.exists():
            shutil.copy2(p, target / p.name)
    snaps = sorted(x for x in snapshot_dir().iterdir() if x.is_dir())
    for old in snaps[:-KEEP_SNAPSHOTS * 2]:          # daily + import snapshots: keep ~2 weeks' worth
        shutil.rmtree(old, ignore_errors=True)
    return target


def snapshots() -> list[Path]:
    return sorted((x for x in snapshot_dir().iterdir() if x.is_dir()), reverse=True)


if __name__ == "__main__":
    args = sys.argv[1:]
    cmd = args[0] if args else ""
    if cmd == "export":
        print(export(args[1] if len(args) > 1 else None))
    elif cmd == "import" and len(args) > 1:
        print(json.dumps(import_data(read_export(args[1]), replace="--replace" in args), indent=2))
    elif cmd == "snapshot":
        print(snapshot("manual"))
    elif cmd == "list":
        print("\n".join(str(p) for p in snapshots()) or "No backups yet.")
    else:
        print(__doc__)
