"""Dreaming: local statistics, AI insights, and that insights stay unsure until confirmed."""
import json
import sys
import time
import unittest

from helpers import DataDirTest


def night(day):
    return time.mktime((2026, 11, day, 23, 30, 0, 0, 0, -1))


class Dream(DataDirTest):
    def seed(self):
        import episodes
        for i, proj in enumerate(["game", "album", "plugin", "game", "album", "game"]):
            episodes.upsert(f"s{i}", proj, f"Worked on {proj}.", started=night(i + 1))

    def test_local_insights(self):
        import dream
        self.seed()
        st = dream.stats()
        self.assertEqual(st["sessions"], 6)
        ins = dream.local_insights(st)
        self.assertIn("User does most of their sessions in the night", ins)
        self.assertIn("User starts many new projects in the night", ins)

    def test_insights_go_grey_and_need_confirming(self):
        import dream
        import store
        from tiered_memory import GREY
        self.seed()
        run = dream.dream(use_ai=False)
        self.assertTrue(run["insights"])
        mem = store.open_memory()
        m = mem.get(run["insights"][0]["id"])
        self.assertEqual((m.tier, m.kind, m.review), (GREY, "insight", "insight"))
        self.assertEqual(len(dream.runs()), 1)
        again = dream.dream(use_ai=False)                       # same insight isn't added twice
        self.assertEqual(again["insights"], [])

    def test_ai_insight(self):
        import ai
        import dream
        import store
        fake = self.dir / "claude.py"
        fake.write_text("import sys, json\nsys.stdin.read()\nprint(json.dumps({'insights': [{'text': "
                        "'User gets the most done on projects with a deadline', 'evidence': 'album sessions'}]}))\n")
        cfg = json.loads((self.dir / "config.json").read_text())
        cfg["ai_extract"] = True
        (self.dir / "config.json").write_text(json.dumps(cfg))
        orig = ai.claude_cmd
        ai.claude_cmd = lambda: [sys.executable, str(fake)]
        try:
            run = dream.dream(use_ai=True)
        finally:
            ai.claude_cmd = orig
        texts = [i["text"] for i in run["insights"]]
        self.assertIn("User gets the most done on projects with a deadline", texts)
        self.assertEqual(store.open_memory().items[0].tier, "grey")

    def test_off_switch(self):
        import dream
        cfg = json.loads((self.dir / "config.json").read_text())
        cfg["dreaming"] = False
        (self.dir / "config.json").write_text(json.dumps(cfg))
        self.assertFalse(dream.due())


if __name__ == "__main__":
    unittest.main()
