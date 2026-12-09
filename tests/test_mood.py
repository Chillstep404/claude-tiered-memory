"""Mood patterns: detection, labels only, patterns go to grey and need confirming, easy to turn off."""
import json
import time
import unittest

from helpers import Clock, DataDirTest


class Detect(unittest.TestCase):
    def test_detect(self):
        from mood import detect
        self.assertEqual(detect("ugh I'm so tired today"), "tired")
        self.assertEqual(detect("olen tosi väsynyt"), "tired")
        self.assertEqual(detect("I'm so hyped about this game"), "hyped")
        self.assertIsNone(detect("the character is tired in the cutscene"))
        self.assertIsNone(detect("I like tea"))


class Patterns(DataDirTest):
    def morning(self, day):
        return time.mktime((2026, 12, day, 8, 0, 0, 0, 0, -1))

    def test_pattern_needs_three_days_and_goes_grey(self):
        import mood
        import store
        from tiered_memory import GREY
        for d in (1, 2):
            mood.note("tired", f"s{d}", now=self.morning(d))
        self.assertEqual(mood.patterns(), [])
        mood.note("tired", "s3", now=self.morning(3))
        mood.note("tired", "s3", now=self.morning(3))             # once per session
        self.assertEqual(len(mood.load()), 3)
        self.assertEqual(mood.patterns(), ["User often feels tired in the morning"])
        with store.memory(meaning=False) as mem:
            added = mood.refresh(mem)
            m = mem.items[0]
            self.assertEqual(added, ["User often feels tired in the morning"])
            self.assertEqual((m.tier, m.kind, m.review), (GREY, "mood", "mood"))
            mem.remember("User often feels tired in the morning", kind="mood", source="mood", confidence=0.45)
            mem.clock = Clock(time.time() + 86400)
            for _ in range(3):
                mem.remember("User often feels tired in the morning", kind="mood", source="mood", confidence=0.45)
            mem.consolidate(save=False)
            self.assertEqual(m.tier, GREY)                        # never promotes on its own
            mem.confirm(m.id)
            mem.consolidate(save=False)
            self.assertNotEqual(m.tier, GREY)

    def test_off_switch(self):
        import mood
        cfg = json.loads((self.dir / "config.json").read_text())
        cfg["mood_tracking"] = False
        (self.dir / "config.json").write_text(json.dumps(cfg))
        self.assertFalse(mood.note("tired", "s1"))
        self.assertEqual(mood.load(), [])

    def test_only_labels_are_stored(self):
        import mood
        mood.note("hyped", "s1", scope="musicapp")
        self.assertEqual(set(mood.load()[0]), {"date", "hour", "weekday", "label", "scope", "session"})


if __name__ == "__main__":
    unittest.main()
