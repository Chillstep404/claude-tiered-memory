"""Goals: storage, progress, weekly check-ins and session start."""
import json
import os
import subprocess
import sys
import time
import unittest

from helpers import SCRIPTS, DataDirTest


class Goals(DataDirTest):
    def test_add_update_finish(self):
        import goals
        g = goals.add("Release the album by March")
        self.assertEqual(goals.add("Release the album by March!")["id"], g["id"])
        goals.update(g["id"], "Mixed 3 of 8 songs")
        goals.update(g["id"], status="done")
        self.assertEqual(goals.active(), [])
        self.assertEqual(goals.get(g["id"])["updates"][0]["note"], "Mixed 3 of 8 songs")

    def test_checkin_once_a_week(self):
        import goals
        g = goals.add("Learn Blender rigging")
        self.assertIsNone(goals.needs_checkin("global"))
        later = time.time() + 8 * 86400
        self.assertEqual(goals.needs_checkin("global", now=later, mark=True)["id"], g["id"])
        self.assertIsNone(goals.needs_checkin("global", now=later + 3600))

    def test_project_goals_stay_in_project(self):
        import goals
        goals.add("Ship the demo", scope="pixelgame")
        self.assertEqual(goals.active("musicapp"), [])
        self.assertEqual(len(goals.active("pixelgame")), 1)

    def test_shown_at_start(self):
        import goals
        goals.add("Release the album by March")
        (self.dir / "state.json").write_text(json.dumps({"download_tried": 4e9, "last_cleanup": 4e9}))
        env = dict(os.environ)
        env.pop("CLAUDE_CODE_ENTRYPOINT", None)
        out = subprocess.run([sys.executable, str(SCRIPTS / "hook.py"), "start"], text=True, env=env,
                             input=json.dumps({"source": "startup", "cwd": str(self.dir), "session_id": "x"}),
                             capture_output=True, timeout=60, encoding="utf-8").stdout
        self.assertIn("The user's goals", out)
        self.assertIn("Release the album", out)


if __name__ == "__main__":
    unittest.main()
