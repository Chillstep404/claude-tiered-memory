"""Timeline events from memories, sessions, goals and the activity log."""
import json
import time
import unittest

from helpers import DataDirTest


class Timeline(DataDirTest):
    def test_events(self):
        import episodes
        import goals
        import store
        import timeline
        with store.memory(meaning=False) as mem:
            m = mem.remember("User prefers Python")
            m.mentions.append("2099-01-01")
        episodes.upsert("s1", "musicapp", "Fixed beat sync.")
        g = goals.add("Release the album")
        goals.update(g["id"], "Mixed 3 songs")
        with open(self.dir / "activity.log", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "event": "consolidate",
                                "to_long": ["User likes tea"], "to_grey": [], "forgotten": ["User had pasta"]}) + "\n")
        ev = timeline.events(30)
        types = {e["type"] for e in ev}
        self.assertTrue({"learned", "session", "goal", "promoted", "forgotten"} <= types)
        self.assertNotIn("again", types)                     # a date in the future is never shown
        self.assertEqual(ev, sorted(ev, key=lambda e: (e["date"], e["time"]), reverse=True))
        days = timeline.per_day(ev, 7)
        self.assertEqual(len(days), 7)
        self.assertGreaterEqual(days[-1][1], 1)


if __name__ == "__main__":
    unittest.main()
