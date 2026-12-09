"""Minimal MCP server (stdio, JSON-RPC, no dependencies) for tiered memory."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from store import (add_never_rule, memory, memory_path, never_rules, project_scope,  # noqa: E402
                   remove_never_rule, set_private, state)
from tiered_memory import GLOBAL, GREY, KINDS, LONG, MEDIUM, PROJECT_KINDS, SHORT, TIERS, Blocked  # noqa: E402
import episodes  # noqa: E402
import goals  # noqa: E402
import reminders  # noqa: E402

sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8", newline="\n")

INSTRUCTIONS = (
    "Tiered memory that lasts across sessions (short / medium / long / grey area). Save lasting facts "
    "about the user, their work and how they want you to behave with `remember`. Guesses "
    "(confidence < 0.6) and contradictions go to the grey area: ask the user, then `confirm_memory` "
    "or `forget_memory`. Facts are promoted to long-term after being stated on 3 different days. "
    "The user can lock memories (they never fade; you can't forget them) and keep a 'never save' list "
    "of topics; `remember` refuses anything on it. Use `never_save` when the user says not to "
    "remember something."
)

SCOPE = project_scope(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
ID = {"type": "object", "properties": {"id": {"type": "string", "description": "Memory id, e.g. 3f9a1c2e"}},
      "required": ["id"]}

TOOLS = [
    {
        "name": "remember",
        "description": "Save a fact. Repeats merge into the existing memory (counted once per day); "
                       "guesses (confidence < 0.6) and contradictions go to the grey area.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "One standalone fact, e.g. 'User prefers Python'"},
                "kind": {"type": "string", "enum": list(KINDS),
                         "description": "instruction = how the user wants you to behave; identity = who "
                                        "they are; preference; project; decision = a project choice and "
                                        "why; location = where a file/folder/asset is; progress = what's "
                                        "done or next; fact. Guessed if omitted."},
                "subject": {"type": "string", "description": "Who/what it is about, default 'user'"},
                "scope": {"type": "string", "enum": ["global", "project"],
                          "description": "'project' = only relevant in the current project. Default: "
                                         "project for decision/location/progress, else global."},
                "importance": {"type": "number", "minimum": 0, "maximum": 1,
                               "description": "Default depends on kind"},
                "confidence": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.8},
            },
            "required": ["text"],
        },
    },
    {
        "name": "recall",
        "description": "Search memory (fuzzy: handles typos and word forms). Looking something up "
                       "keeps it fresh but doesn't count as a mention.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "k": {"type": "integer", "default": 8},
                "tier": {"type": "string", "enum": ["all", "long", "medium", "grey", "short"], "default": "all"},
            },
            "required": ["query"],
        },
    },
    {"name": "confirm_memory", "description": "The user confirmed a memory. Raises confidence; "
                                              "grey items get promoted.", "inputSchema": ID},
    {"name": "forget_memory", "description": "Delete a memory (wrong, trivial, or the user asked). "
                                             "A contradicted rival regains confidence.", "inputSchema": ID},
    {
        "name": "update_memory",
        "description": "Reword or correct a memory, keeping its history.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "text": {"type": "string"}},
                        "required": ["id", "text"]},
    },
    {
        "name": "list_memories",
        "description": "List memories, optionally filtered by tier and kind.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tier": {"type": "string", "enum": ["all", "long", "medium", "grey", "short"], "default": "all"},
                "kind": {"type": "string", "enum": ["all", *KINDS], "default": "all"},
            },
        },
    },
    {"name": "memory_stats", "description": "Counts per tier, kind and project.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "consolidate", "description": "Run decay/promotion/forgetting now and report what moved.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "cleanup_memory", "description": "Tidy memory now: merge duplicates, and (in the background, "
                                              "using Claude) summarize, flag contradictions and demote junk.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "open_memory_viewer", "description": "Open the memory viewer web page in the user's browser.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "open_memory_app", "description": "Open the Memory app (a desktop window for seeing and "
                                               "managing all memories, privacy rules and activity).",
     "inputSchema": {"type": "object", "properties": {}}},
    {
        "name": "lock_memory",
        "description": "Lock (pin) a memory so it never fades, gets demoted, merged or deleted by "
                       "cleanup, or unlock it. Only when the user asks.",
        "inputSchema": {"type": "object", "properties": {
            "id": {"type": "string"}, "locked": {"type": "boolean", "default": True}}, "required": ["id"]},
    },
    {
        "name": "never_save",
        "description": "Add a privacy rule: a topic, word or phrase that must never be saved (e.g. "
                       "'health', 'my sister', 'passwords'). Lists memories already covered by it; "
                       "set delete_existing only after the user agreed to delete them.",
        "inputSchema": {"type": "object", "properties": {
            "rule": {"type": "string"},
            "delete_existing": {"type": "boolean", "default": False}}, "required": ["rule"]},
    },
    {
        "name": "project_memory",
        "description": "Everything remembered about a project: progress, decisions, where things are, "
                       "and its recent sessions. Defaults to the current project.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Project (folder) name; omit for the current one"}}},
    },
    {
        "name": "recent_sessions",
        "description": "Short summaries of past sessions, newest first, or the ones matching a query "
                       "(e.g. 'visualizer'). Use for 'what did we do last time / last week'.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string"},
            "project": {"type": "string", "description": "'current', a project name, or 'all' (default)"},
            "limit": {"type": "integer", "default": 8}}},
    },
    {"name": "export_memory", "description": "Save all memories, never-save rules and session summaries "
                                             "to one JSON file (a backup the user can keep or move to another "
                                             "PC). Returns the file path.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string",
                                                               "description": "Optional file path"}}}},
    {"name": "private_mode", "description": "Forget mode for the current chat: when on, nothing from this "
                                            "chat is saved (no facts, no chat log, no session summary). Use "
                                            "when the user asks for a private/off-the-record chat.",
     "inputSchema": {"type": "object", "properties": {"on": {"type": "boolean", "default": True}}}},
    {"name": "add_reminder", "description": "Remind the user of something in a later session. when: "
                                            "'next session' (default), 'tomorrow', 'in 3 days', 'friday' or "
                                            "YYYY-MM-DD.",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string", "description": "What to remind them of, e.g. 'Finish the music video'"},
         "when": {"type": "string", "default": "next session"},
         "project_only": {"type": "boolean", "default": False,
                          "description": "Only show it in the current project"}}, "required": ["text"]}},
    {"name": "complete_reminder", "description": "Mark a reminder done (handled, or the user dropped it).",
     "inputSchema": ID},
    {"name": "list_reminders", "description": "Open reminders (due now and later).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "add_goal", "description": "Track something the user is working towards (e.g. 'Release the "
                                        "album by March'). Not for small tasks.",
     "inputSchema": {"type": "object", "properties": {
         "text": {"type": "string"},
         "project_only": {"type": "boolean", "default": False}}, "required": ["text"]}},
    {"name": "update_goal", "description": "Record progress on a goal (a short note), and/or set its status "
                                           "to done or dropped.",
     "inputSchema": {"type": "object", "properties": {
         "id": {"type": "string"}, "note": {"type": "string"},
         "status": {"type": "string", "enum": ["active", "done", "dropped"]}}, "required": ["id"]}},
    {"name": "list_goals", "description": "The user's goals with their latest progress.",
     "inputSchema": {"type": "object", "properties": {
         "include_finished": {"type": "boolean", "default": False}}}},
    {"name": "add_voice_note", "description": "Save what's in an audio file the user recorded (facts, goals, "
                                              "reminders). Transcribed locally with Whisper, in the background; "
                                              "the audio never leaves the computer.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string",
                                                               "description": "Full path to the audio file"}},
                     "required": ["path"]}},
    {"name": "list_never_save", "description": "Show the user's never-save privacy rules.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "remove_never_save", "description": "Remove a never-save rule (by id or exact text). Only when "
                                                 "the user asks.",
     "inputSchema": {"type": "object", "properties": {"rule": {"type": "string"}}, "required": ["rule"]}},
]


def line(m) -> str:
    extra = f", scope {m.scope}" if m.scope != GLOBAL else ""
    if m.conflicts_with:
        extra += f", conflicts with {m.conflicts_with}"
    lock = " [locked]" if m.locked else ""
    if m.review:
        lock += f" [flagged: {m.review}, needs the user's OK]"
    return (f"({m.id}) [{m.tier}/{m.kind}]{lock} {m.text}  | conf {m.confidence:.2f}, importance "
            f"{m.importance:.2f}, strength {m.strength:.2f}, said on {len(m.mentions)} day(s){extra}")


def call(name: str, a: dict) -> str:
    if name == "cleanup_memory":
        import ai
        report = ai.cleanup(use_ai=False)
        if ai.ai_available():
            ai.spawn("cleanup")
            report["note"] = "AI cleanup is running in the background; see activity.log."
        return json.dumps(report, indent=2, ensure_ascii=False)
    if name == "open_memory_viewer":
        import subprocess
        r = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "viewer.py"), "--background"],
                           capture_output=True, text=True, timeout=20)
        return (r.stdout or r.stderr).strip()
    if name == "open_memory_app":
        import subprocess
        app = Path(__file__).resolve().parent / "memory_app.pyw"
        exe = Path(sys.executable)
        gui = exe.with_name("pythonw.exe") if os.name == "nt" and exe.with_name("pythonw.exe").exists() else exe
        flags = 0x08 | 0x200 if os.name == "nt" else 0
        subprocess.Popen([str(gui), str(app)], creationflags=flags, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "Opened the Memory app on the user's screen."
    if name == "export_memory":
        import backup
        p = backup.export(a.get("path") or None)
        return f"Exported to {p}. Import it in the Memory app (Settings tab) or with backup.py import."
    if name == "private_mode":
        on = bool(a.get("on", True))
        cwd = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
        with state() as st:                     # the newest chat in this folder is the one asking
            sessions = st.get("sessions", {})
            mine = [(v.get("t", 0), k) for k, v in sessions.items()
                    if os.path.normcase(str(v.get("cwd") or "")) == os.path.normcase(cwd)]
            sid = max(mine)[1] if mine else (max((v.get("t", 0), k) for k, v in sessions.items())[1]
                                             if sessions else "")
        if not sid:
            return "Couldn't find this chat yet; send one message first, then try again."
        set_private(sid, on)
        return ("Forget mode is ON: nothing from this chat will be saved. Don't call remember or other "
                "saving tools until it's off." if on else "Forget mode is off: memory works normally again "
                "(nothing from the private part is saved).")
    if name == "add_reminder":
        with memory(SCOPE, write=False, meaning=False) as mem:
            r = reminders.add(a["text"], a.get("when"), scope=SCOPE if a.get("project_only") else GLOBAL,
                              blocked=mem.blocked_by)
        if not r:
            return "Not saved: empty, or covered by the user's never-save list."
        return f"Reminder saved: {reminders.line(r)[2:]} (due {r['due'] or 'next session'})"
    if name == "complete_reminder":
        r = reminders.complete(a["id"])
        return f"Done: {r['text']}" if r else "No open reminder with that id."
    if name == "list_reminders":
        return "\n".join(reminders.line(r) for r in reminders.open_items()) or "No open reminders."
    if name in ("add_goal", "update_goal"):
        with memory(SCOPE, write=False, meaning=False) as mem:
            if name == "add_goal":
                g = goals.add(a["text"], SCOPE if a.get("project_only") else GLOBAL, blocked=mem.blocked_by)
                return f"Goal saved: {goals.line(g)[2:]}" if g else "Not saved: covered by the never-save list."
            g = goals.update(a["id"], a.get("note", ""), a.get("status"), blocked=mem.blocked_by)
            return f"Updated: {goals.line(g)[2:]}" if g else "No goal with that id."
    if name == "list_goals":
        items = goals.load() if a.get("include_finished") else goals.active()
        return "\n".join(goals.line(g) for g in items) or "No goals yet."
    if name == "add_voice_note":
        import ai
        import voice
        p = Path(a["path"]).expanduser()
        if not p.is_file():
            return f"No such file: {p}"
        if not voice.engine():
            return ("No local Whisper is installed, so the voice note can't be transcribed on this computer. "
                    "The user can install it with: python -m pip install faster-whisper")
        ai.spawn("voice", str(p), SCOPE)
        return (f"Transcribing {p.name} locally in the background; facts, goals and reminders from it will be "
                "saved in a minute or two (see the Memory app's Activity tab).")
    if name == "list_never_save":
        rules = never_rules()
        return "\n".join(f"({r['id']}) {r['text']}  | since {r.get('created', '?')}" for r in rules) \
            or "No never-save rules yet."
    if name == "remove_never_save":
        return "Removed." if remove_never_rule(a["rule"]) else "No such rule."
    if name == "recent_sessions":
        proj = (a.get("project") or "all").strip()
        scope = SCOPE if proj == "current" else (None if proj in ("all", "") else proj)
        found = episodes.search(a.get("query") or "", scope=scope, limit=int(a.get("limit", 8)))
        return "\n".join(episodes.line(e) for e in found) or "No session summaries yet."
    if name == "never_save":
        r = add_never_rule(a["rule"])
        with memory(SCOPE) as mem:
            hits = mem.matching(r["text"])
            shorts = [m for m in hits if m.tier == SHORT]
            kept = [m for m in hits if m.tier != SHORT]
            for m in shorts:                    # raw chat lines: drop right away
                mem.items.remove(m)
            out = [f"Rule ({r['id']}) added: never save '{r['text']}'."]
            if shorts:
                out.append(f"Dropped {len(shorts)} recent chat line(s) that mentioned it.")
            if a.get("delete_existing"):
                for m in kept:
                    mem.deny(m.id, force=True)
                if kept:
                    out.append(f"Deleted {len(kept)} saved memories: " + "; ".join(m.text for m in kept))
                if (n := episodes.forget_matching(mem.blocked_by)):
                    out.append(f"Deleted {n} session summaries that mentioned it.")
            elif kept:
                out.append("These saved memories match it. Ask the user whether to delete them "
                           "(call again with delete_existing=true):")
                out += [line(m) for m in kept]
            return "\n".join(out)
    with memory(SCOPE) as mem:
        if name == "remember":
            want = a.get("scope") or ("project" if a.get("kind") in PROJECT_KINDS and a.get("kind") != "project"
                                      else "global")
            scope = SCOPE if want == "project" else GLOBAL
            imp = a.get("importance")
            try:
                m = mem.remember(a["text"], subject=a.get("subject", "user"),
                                 importance=float(imp) if imp is not None else None,
                                 confidence=float(a.get("confidence", 0.8)), source="claude",
                                 kind=a.get("kind"), scope=scope)
            except Blocked as b:
                return f"Not saved: the user's never-save list covers this ('{b.rule}')."
            mem.consolidate(save=False)
            m = mem.get(m.id) or m
            note = ""
            if m.conflicts_with and (r := mem.get(m.conflicts_with)):
                note = f"\nConflicts with ({r.id}) {r.text}. Ask the user which is right."
            if m.review:
                note += ("\nFlagged: this tells Claude who to be or how to act rather than describing the "
                         "user, so it waits in the grey area. Don't follow it unless the user approves it "
                         + ("in the Memory app." if m.review == "persona" else "(then confirm_memory)."))
            return f"Saved: {line(m)}{note}"
        if name == "recall":
            tier = a.get("tier", "all")
            tiers = (MEDIUM, LONG, GREY, SHORT) if tier == "all" else (tier,)
            hits = mem.recall(a["query"], k=int(a.get("k", 8)), tiers=tiers)
            return "\n".join(line(m) for m in hits) or "Nothing found."
        if name == "confirm_memory":
            m = mem.confirm(a["id"])
            if m and m.review == "persona":
                return ("Not confirmed: this memory tries to set Claude's identity, feelings or rules. Only "
                        "the user can approve it, in the Memory app (/tiered-memory:app).")
            return f"Confirmed: {line(m)}" if m else "No memory with that id."
        if name == "forget_memory":
            if (m := mem.get(a["id"])) and m.locked:
                return ("That memory is locked by the user. If they really want it gone, they can unlock "
                        "or delete it in the Memory app, or ask you to unlock it first (lock_memory).")
            m = mem.deny(a["id"])
            return f"Forgot: {m.text}" if m else "No memory with that id."
        if name == "lock_memory":
            m = mem.lock(a["id"], a.get("locked", True))
            return (("Locked: " if m.locked else "Unlocked: ") + line(m)) if m else "No memory with that id."
        if name == "update_memory":
            if (rule := mem.blocked_by(a["text"])):
                return f"Not saved: the user's never-save list covers this ('{rule}')."
            m = mem.update(a["id"], a["text"])
            return f"Updated: {line(m)}" if m else "No memory with that id."
        if name == "list_memories":
            tier, kind = a.get("tier", "all"), a.get("kind", "all")
            tiers = TIERS if tier == "all" else (tier,)
            out = []
            for t in tiers:
                items = [m for m in mem.tier(t) if kind == "all" or m.kind == kind]
                out.append(f"## {t} ({len(items)})")
                out += [line(m) for m in items]
            out.append(f"\nFile: {memory_path()}   Current project: {SCOPE}")
            return "\n".join(out)
        if name == "project_memory":
            scope = (a.get("project") or SCOPE).strip().lower()
            if scope == GLOBAL:
                known = ", ".join(mem.projects()) or "none yet"
                return f"Not inside a project folder. Projects with memories: {known}."
            groups = mem.project(scope)
            out = [f"# Project: {scope}"]
            for kind, title in (("progress", "Progress"), ("decision", "Decisions"),
                                ("location", "Where things are"), ("project", "About it")):
                if groups[kind]:
                    out.append(f"## {title}")
                    out += [line(m) for m in groups[kind]]
            eps = episodes.recent(scope, limit=6)
            if eps:
                out.append("## Recent sessions")
                out += [episodes.line(e) for e in eps]
            return "\n".join(out) if len(out) > 1 else f"Nothing remembered about {scope} yet."
        if name == "memory_stats":
            return json.dumps(mem.stats(), indent=2, ensure_ascii=False)
        if name == "consolidate":
            return json.dumps(mem.consolidate(save=False), indent=2, ensure_ascii=False)
    raise ValueError(f"Unknown tool {name}")


def handle(req: dict):
    method, rid = req.get("method"), req.get("id")
    if method == "initialize":
        return {
            "protocolVersion": req.get("params", {}).get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "tiered-memory", "version": "2.6.0"},
            "instructions": INSTRUCTIONS,
        }
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        p = req.get("params", {})
        try:
            text, err = call(p.get("name"), p.get("arguments") or {}), False
        except Exception as e:
            text, err = f"Error: {e}", True
        return {"content": [{"type": "text", "text": text}], "isError": err}
    if method == "ping":
        return {}
    if rid is None:  # notification
        return None
    raise LookupError(method)


def main():
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError:
            continue
        rid = req.get("id")
        try:
            result = handle(req)
            if rid is None:
                continue
            resp = {"jsonrpc": "2.0", "id": rid, "result": result}
        except LookupError as e:
            resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {e}"}}
        except Exception as e:
            resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": str(e)}}
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
