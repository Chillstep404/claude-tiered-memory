"""The MCP server and the hooks, run as Claude Code runs them (separate processes)."""
import json
import os
import subprocess
import sys
import unittest

from helpers import SCRIPTS, DataDirTest


class Processes(DataDirTest):
    def setUp(self):
        super().setUp()
        # pretend the model download was just tried, so hooks don't start one
        (self.dir / "state.json").write_text(json.dumps({"download_tried": 4e9, "last_cleanup": 4e9}),
                                             encoding="utf-8")
        self.env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.dir / "mygame"))
        self.env.pop("CLAUDE_CODE_ENTRYPOINT", None)

    def run_py(self, script, *args, stdin=""):
        r = subprocess.run([sys.executable, str(SCRIPTS / script), *args], input=stdin, text=True,
                           capture_output=True, env=self.env, timeout=60, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def rpc(self, *calls):
        reqs = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}]
        reqs += [{"jsonrpc": "2.0", "id": i + 1, "method": "tools/call",
                  "params": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls)]
        out = self.run_py("server.py", stdin="\n".join(json.dumps(r) for r in reqs) + "\n")
        res = {}
        for line in out.splitlines():
            d = json.loads(line)
            if d["id"]:
                res[d["id"]] = d["result"]["content"][0]["text"]
        return [res[i + 1] for i in range(len(calls))]

    def test_server_tools(self):
        saved, listed, blocked, proj = self.rpc(
            ("remember", {"text": "User prefers Python"}),
            ("list_memories", {}),
            ("never_save", {"rule": "passwords"}),
            ("remember", {"text": "User decided to use Godot 4", "kind": "decision"}),
        )
        self.assertIn("Saved", saved)
        self.assertIn("User prefers Python", listed)
        self.assertIn("never save 'passwords'", blocked)
        self.assertIn("Saved", proj)
        (no,) = self.rpc(("remember", {"text": "User's passwords are in a notebook"}))
        self.assertIn("Not saved", no)
        (p,) = self.rpc(("project_memory", {}))
        self.assertIn("Godot 4", p)

    def test_tools_list_is_valid(self):
        out = self.run_py("server.py", stdin=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n")
        tools = json.loads(out)["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertEqual(len(names), len(set(names)))
        for t in tools:
            self.assertEqual(t["inputSchema"]["type"], "object")

    def test_hooks(self):
        cwd = str(self.dir / "mygame")
        self.run_py("hook.py", "prompt", stdin=json.dumps(
            {"prompt": "I decided to use Godot 4 for this game", "cwd": cwd, "session_id": "t1"}))
        self.rpc(("remember", {"text": "User decided to use Godot 4", "kind": "decision"}))
        out = self.run_py("hook.py", "start", stdin=json.dumps({"source": "startup", "cwd": cwd, "session_id": "t2"}))
        self.assertIn("This project (mygame)", out)
        self.assertIn("Godot 4", out)
        self.run_py("hook.py", "end", stdin=json.dumps({"cwd": cwd, "session_id": "t1"}))

    def test_disabled_hooks_record_nothing(self):
        self.env["TIERED_MEMORY_DISABLE"] = "1"
        self.run_py("hook.py", "prompt", stdin=json.dumps({"prompt": "I like tea", "cwd": "/", "session_id": "x"}))
        self.assertFalse((self.dir / "memory.json").exists())


if __name__ == "__main__":
    unittest.main()
