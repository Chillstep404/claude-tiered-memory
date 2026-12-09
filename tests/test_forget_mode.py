"""Forget mode: a private chat saves nothing, and its part of the transcript is never read."""
import json
import os
import subprocess
import sys
import unittest

from helpers import SCRIPTS, DataDirTest

FAKE_CLAUDE = """import sys, json
p = sys.stdin.read()
open(sys.argv[0] + '.prompt', 'w', encoding='utf-8').write(p)
print(json.dumps({"add": [], "confirm": [], "forget": [], "update": [], "episode": "Talked."}))
"""


class ForgetMode(DataDirTest):
    def setUp(self):
        super().setUp()
        (self.dir / "state.json").write_text(json.dumps({"download_tried": 4e9, "last_cleanup": 4e9}),
                                             encoding="utf-8")
        self.env = dict(os.environ)
        self.env.pop("CLAUDE_CODE_ENTRYPOINT", None)
        self.transcript = self.dir / "t.jsonl"
        self.transcript.write_text("", encoding="utf-8")

    def say(self, text, sid="s1"):
        with open(self.transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
        r = subprocess.run([sys.executable, str(SCRIPTS / "hook.py"), "prompt"], text=True, env=self.env,
                           input=json.dumps({"prompt": text, "cwd": str(self.dir), "session_id": sid,
                                             "transcript_path": str(self.transcript)}),
                           capture_output=True, timeout=60, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def short_lines(self):
        import store
        return [m.text for m in store.open_memory().tier("short")]

    def test_private_chat_saves_nothing(self):
        self.say("I like tea")
        self.say("/tiered-memory:private")
        out = self.say("my secret plan is to move to Japan")
        self.assertIn("Forget mode is on", out)
        self.say("/tiered-memory:private off")
        self.say("I like coffee")
        lines = self.short_lines()
        self.assertIn("user: I like tea", lines)
        self.assertIn("user: I like coffee", lines)
        self.assertFalse(any("Japan" in t for t in lines))
        log = (self.dir / "activity.log").read_text(encoding="utf-8")
        self.assertNotIn("Japan", log)

    def test_extraction_stops_where_private_starts(self):
        import ai
        import store
        fake = self.dir / "claude.py"
        fake.write_text(FAKE_CLAUDE, encoding="utf-8")
        self.say("I like tea")
        self.say("/tiered-memory:private")
        self.say("my secret plan is to move to Japan")
        store.set_private("s1", True)                       # still on
        cfg = json.loads((self.dir / "config.json").read_text())
        cfg.update(ai_extract=True, claude_path=str(fake))
        (self.dir / "config.json").write_text(json.dumps(cfg))
        orig = ai.claude_cmd
        ai.claude_cmd = lambda: [sys.executable, str(fake)]
        try:
            ai.extract("s1", str(self.transcript), str(self.dir))
        finally:
            ai.claude_cmd = orig
        prompt = (self.dir / "claude.py.prompt").read_text(encoding="utf-8")
        self.assertIn("I like tea", prompt)
        self.assertNotIn("Japan", prompt)

    def test_turning_off_skips_private_part(self):
        import store
        self.say("/tiered-memory:private")
        self.say("my secret plan is to move to Japan")
        sess = store.set_private("s1", False)
        self.assertEqual(sess["extracted_line"], 2)

    def test_global_pause(self):
        cfg = json.loads((self.dir / "config.json").read_text())
        cfg["paused"] = True
        (self.dir / "config.json").write_text(json.dumps(cfg))
        self.say("I like tea")
        self.assertEqual(self.short_lines(), [])


if __name__ == "__main__":
    unittest.main()
