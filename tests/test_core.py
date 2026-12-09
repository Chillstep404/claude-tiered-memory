"""Core memory behaviour: tiers, promotion, decay, grey area, conflicts, slots, privacy, locks."""
import unittest

from helpers import Clock
from tiered_memory import (GREY, LONG, MEDIUM, SHORT, Blocked, TieredMemory, detect_slot, guess_kind,
                           rule_matches, similarity)


class Tiers(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.mem = TieredMemory(clock=self.clock)

    def test_fact_starts_medium(self):
        m = self.mem.remember("User prefers Python")
        self.assertEqual(m.tier, MEDIUM)

    def test_guess_goes_grey(self):
        self.assertEqual(self.mem.remember("User maybe likes jazz", confidence=0.4).tier, GREY)

    def test_repeat_same_day_counts_once(self):
        for _ in range(5):
            m = self.mem.remember("User likes white")
        self.assertEqual(len(m.mentions), 1)
        self.mem.consolidate(save=False)
        self.assertEqual(m.tier, MEDIUM)

    def test_promotes_after_three_days(self):
        for _ in range(3):
            m = self.mem.remember("User prefers Python", importance=0.8, confidence=0.9)
            self.clock.days(1)
        self.mem.consolidate(save=False)
        self.assertEqual(m.tier, LONG)

    def test_recall_does_not_count_as_mention(self):
        m = self.mem.remember("User prefers Python")
        for _ in range(3):
            self.clock.days(1)
            self.mem.recall("python")
        self.assertEqual(len(m.mentions), 1)

    def test_medium_fades(self):
        self.mem.remember("User had pasta", importance=0.2)
        self.clock.days(120)
        report = self.mem.consolidate(save=False)
        self.assertIn("User had pasta", report["forgotten"])

    def test_grey_expires(self):
        self.mem.remember("User maybe likes jazz", confidence=0.4)
        self.clock.days(20)
        self.assertIn("User maybe likes jazz", self.mem.consolidate(save=False)["forgotten"])

    def test_short_term_is_capped(self):
        for i in range(40):
            self.mem.hear("user", f"line {i}")
        self.assertEqual(len(self.mem.tier(SHORT)), 20)

    def test_end_session_keeps_tail(self):
        for i in range(10):
            self.mem.hear("user", f"line {i}")
        self.mem.end_session(keep_short=3)
        self.assertEqual([m.text for m in self.mem.tier(SHORT)], ["user: line 7", "user: line 8", "user: line 9"])


class Conflicts(unittest.TestCase):
    def setUp(self):
        self.mem = TieredMemory(clock=Clock())

    def test_slot_conflict_goes_grey(self):
        old = self.mem.remember("User's favorite color is white")
        new = self.mem.remember("User's favorite color is blue")
        self.assertEqual(new.tier, GREY)
        self.assertEqual(new.conflicts_with, old.id)

    def test_negation_conflict(self):
        self.mem.remember("User likes coffee")
        self.assertEqual(self.mem.remember("User does not like coffee").tier, GREY)

    def test_confirming_new_claim_wins(self):
        old = self.mem.remember("User lives in Helsinki")
        new = self.mem.remember("User lives in Tampere")
        self.mem.confirm(new.id)
        self.assertEqual(new.tier, MEDIUM)
        self.assertEqual(old.tier, GREY)

    def test_deny_restores_rival(self):
        old = self.mem.remember("User lives in Helsinki")
        before = old.confidence
        new = self.mem.remember("User lives in Tampere")
        self.mem.deny(new.id)
        self.assertIsNone(self.mem.get(new.id))
        self.assertGreaterEqual(old.confidence, before * 0.85)

    def test_same_fact_merges(self):
        a = self.mem.remember("User prefers Python")
        b = self.mem.remember("user prefers python!")
        self.assertIs(a, b)


class TextTools(unittest.TestCase):
    def test_slots(self):
        self.assertEqual(detect_slot("User's name is Ana")[0], "name")
        self.assertEqual(detect_slot("User's favourite colour is white")[0], "favorite:color")

    def test_kinds(self):
        self.assertEqual(guess_kind("Always answer in English"), "instruction")
        self.assertEqual(guess_kind("User prefers Python"), "preference")
        self.assertEqual(guess_kind("User decided to use Godot 4"), "decision")
        self.assertEqual(guess_kind("The sprites folder is in assets/sprites/"), "location")
        self.assertEqual(guess_kind("Beat sync is finished; next step is particles"), "progress")

    def test_similarity(self):
        typo = similarity("User drinks coffee daily", "user drinks coffe daily")
        other = similarity("User drinks coffee daily", "User lives in Tampere")
        self.assertGreater(typo, 0.6)
        self.assertLess(other, 0.2)


class Privacy(unittest.TestCase):
    def setUp(self):
        self.mem = TieredMemory(clock=Clock())
        self.mem.never = ["health", "my sister"]

    def test_rule_matching(self):
        self.assertTrue(rule_matches("health", "User is healthy"))
        self.assertTrue(rule_matches("my sister", "User's sister is Ana"))
        self.assertFalse(rule_matches("cat", "User has a category list"))
        self.assertFalse(rule_matches("money", "User likes monkeys"))

    def test_blocked_remember(self):
        with self.assertRaises(Blocked):
            self.mem.remember("User has a health problem")

    def test_blocked_hear(self):
        self.assertIsNone(self.mem.hear("user", "my health is bad"))
        self.assertEqual(self.mem.tier(SHORT), [])

    def test_matching_lists_existing(self):
        self.mem.never = []
        self.mem.remember("User's sister is Ana")
        self.assertEqual(len(self.mem.matching("sister")), 1)


class Locks(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.mem = TieredMemory(clock=self.clock)

    def test_locked_never_fades(self):
        m = self.mem.remember("User had pasta", importance=0.2)
        self.mem.lock(m.id)
        self.clock.days(400)
        self.mem.consolidate(save=False)
        self.assertIsNotNone(self.mem.get(m.id))
        self.assertEqual(m.strength, 1.0)

    def test_locked_needs_force_to_delete(self):
        m = self.mem.remember("User prefers Python")
        self.mem.lock(m.id)
        self.assertIsNone(self.mem.deny(m.id))
        self.assertIsNotNone(self.mem.deny(m.id, force=True))

    def test_locked_not_merged(self):
        a = self.mem.remember("User prefers Python")
        b = self.mem.remember("User likes Python a lot")
        self.mem.lock(a.id)
        self.assertNotIn(a.id, [i for g in self.mem.find_duplicates() for i in g])
        self.assertIsNot(self.mem.merge([a.id, b.id]), a)


class Scopes(unittest.TestCase):
    def test_all_means_global(self):
        from tiered_memory import GLOBAL, norm_scope
        for s in ("all", "Global", "", None, " ALL "):
            self.assertEqual(norm_scope(s), GLOBAL)
        self.assertEqual(norm_scope("MusicApp"), "musicapp")
        mem = TieredMemory(clock=Clock())
        self.assertEqual(mem.remember("User prefers Python", scope="all").scope, GLOBAL)


class Progress(unittest.TestCase):
    def test_newest_wording_and_cap(self):
        mem = TieredMemory(clock=Clock())
        mem.remember("Step 1 of the menu screen is done", kind="progress", scope="game")
        m = mem.remember("Step 2 of the menu screen is done", kind="progress", scope="game")
        self.assertEqual(m.text, "Step 2 of the menu screen is done")
        for t in ("Boss fight works", "Save system works", "Shop UI drawn", "Sound mixing done", "Map editor done"):
            mem.remember(t, kind="progress", scope="game")
        mem.consolidate(save=False)
        self.assertEqual(len(mem.project("game")["progress"]), 4)

    def test_progress_never_conflicts(self):
        mem = TieredMemory(clock=Clock())
        mem.remember("Menu screen is done", kind="progress", scope="game")
        self.assertNotEqual(mem.remember("Menu screen is not done", kind="progress", scope="game").tier, GREY)


if __name__ == "__main__":
    unittest.main()
