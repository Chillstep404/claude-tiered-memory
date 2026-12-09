"""Saving, loading, migration, never-save rules file and session summaries."""
import json
import unittest

from helpers import DataDirTest


class Storage(DataDirTest):
    def test_round_trip(self):
        import store
        with store.memory(meaning=False) as mem:
            mem.remember("User prefers Python")
            mem.lock(mem.items[0].id)
        mem = store.open_memory()
        self.assertEqual(mem.items[0].text, "User prefers Python")
        self.assertTrue(mem.items[0].locked)

    def test_migrates_v0_list(self):
        import store
        store.memory_path().write_text(json.dumps([
            {"text": "User likes white", "tier": "long", "hits": 9}]), encoding="utf-8")
        mem = store.open_memory()
        self.assertEqual(mem.items[0].tier, "medium")          # v0.1 over-counted: reset
        self.assertEqual(len(mem.items[0].mentions), 1)

    def test_scope_all_is_fixed_on_load(self):
        import store
        store.memory_path().write_text(json.dumps({"version": 1, "items": [
            {"text": "User likes tea", "tier": "medium", "scope": "all", "mentions": ["2026-12-08"],
             "kind": "preference"}]}), encoding="utf-8")
        mem = store.open_memory()
        self.assertEqual(mem.items[0].scope, "global")
        self.assertEqual([m.text for m in mem.ranked("medium", 5, scope="mygame")], ["User likes tea"])

    def test_never_rules_file(self):
        import store
        r = store.add_never_rule("health")
        self.assertEqual(store.add_never_rule("Health")["id"], r["id"])    # no duplicates
        self.assertEqual(store.open_memory().never, ["health"])
        self.assertTrue(store.remove_never_rule(r["id"]))
        self.assertEqual(store.never_rules(), [])

    def test_no_lock_left_behind(self):
        import store
        with store.memory(meaning=False) as mem:
            mem.remember("User prefers Python")
        self.assertEqual(list(self.dir.glob("*.lock")), [])


class Episodes(DataDirTest):
    def test_one_per_session_and_search(self):
        import episodes
        episodes.upsert("s1", "musicapp", "Fixed the music visualizer beat sync in Godot 4.")
        episodes.upsert("s1", "musicapp", "Fixed the visualizer beat sync and added particles.")
        episodes.upsert("s2", "pixelgame", "Drew the hero idle animation in Aseprite.")
        self.assertEqual(len(episodes.load()), 2)
        self.assertEqual([e["session"] for e in episodes.search("visualiser")], ["s1"])
        self.assertEqual([e["session"] for e in episodes.recent("pixelgame")], ["s2"])

    def test_rough_never_overwrites_ai(self):
        import episodes
        episodes.upsert("s1", "x", "Good summary.", source="ai")
        episodes.upsert("s1", "x", "Talked about: hi", source="rough")
        self.assertEqual(episodes.for_session("s1")["summary"], "Good summary.")

    def test_blocked_summary_not_saved(self):
        import episodes
        self.assertIsNone(episodes.upsert("s1", "x", "Talked about health", blocked=lambda t: "health"))


if __name__ == "__main__":
    unittest.main()
