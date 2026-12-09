"""Reminders: parsing, storage, due logic, hooks and tools."""
import datetime as dt
import json
import os
import subprocess
import sys
import unittest

from helpers import SCRIPTS, DataDirTest


class Parsing(unittest.TestCase):
    def test_from_text(self):
        from reminders import from_text
        self.assertEqual(from_text("remind me next session to finish the video"), ("Finish the video", "next session"))
        self.assertEqual(from_text("can you remind me to call mom tomorrow"), ("Call mom", "tomorrow"))
        self.assertIsNone(from_text("I like tea"))

    def test_parse_when(self):
        from reminders import parse_when
        d = dt.date(2026, 12, 9)                                   # a Wednesday
        self.assertIsNone(parse_when("next session", d))
        self.assertEqual(parse_when("tomorrow", d), "2026-12-10")
        self.assertEqual(parse_when("in 2 weeks", d), "2026-12-23")
        self.assertEqual(parse_when("friday", d), "2026-12-11")
        self.assertEqual(parse_when("2026-12-24", d), "2026-12-24")


class Store(DataDirTest):
    def test_due_and_done(self):
        import reminders
        a = reminders.add("Finish the video")
        reminders.add("Finish the video!")                         # duplicate merges
        b = reminders.add("Buy strings", "2099-01-01")
        c = reminders.add("Export sprites", scope="pixelgame")
        self.assertEqual(len(reminders.open_items()), 3)
        self.assertEqual([r["id"] for r in reminders.due("global")], [a["id"]])
        self.assertEqual({r["id"] for r in reminders.due("pixelgame")}, {a["id"], c["id"]})
        reminders.complete(a["id"])
        self.assertEqual(reminders.due("global"), [])
        self.assertIn(b["id"], [r["id"] for r in reminders.open_items()])

    def test_never_save(self):
        import reminders
        self.assertIsNone(reminders.add("Call the doctor about my health", blocked=lambda t: "health"))


class Hooks(DataDirTest):
    def setUp(self):
        super().setUp()
        (self.dir / "state.json").write_text(json.dumps({"download_tried": 4e9, "last_cleanup": 4e9}),
                                             encoding="utf-8")
        self.env = dict(os.environ)
        self.env.pop("CLAUDE_CODE_ENTRYPOINT", None)

    def hook(self, action, payload):
        r = subprocess.run([sys.executable, str(SCRIPTS / "hook.py"), action], input=json.dumps(payload),
                           text=True, capture_output=True, env=self.env, timeout=60, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_said_then_shown_next_session(self):
        out = self.hook("prompt", {"prompt": "remind me next session to finish the video", "cwd": str(self.dir),
                                   "session_id": "a"})
        self.assertIn("Saved a reminder", out)
        start = self.hook("start", {"source": "startup", "cwd": str(self.dir), "session_id": "b"})
        self.assertIn("Reminders due now", start)
        self.assertIn("Finish the video", start)

    def test_not_in_forget_mode(self):
        self.hook("prompt", {"prompt": "/tiered-memory:private", "cwd": str(self.dir), "session_id": "a"})
        self.hook("prompt", {"prompt": "remind me next session to finish the video", "cwd": str(self.dir),
                             "session_id": "a"})
        import reminders
        self.assertEqual(reminders.open_items(), [])


if __name__ == "__main__":
    unittest.main()
