"""Voice notes: local transcription is swapped for a fake; private sentences never reach the AI."""
import json
import sys
import unittest

from helpers import DataDirTest


class Voice(DataDirTest):
    def setUp(self):
        super().setUp()
        import voice
        self._t, self._e = voice.transcribe, voice.engine
        voice.transcribe = lambda p: ("Hi memory. I started learning the cello this week. My health has been bad "
                                      "lately. Remind me next session to tune the guitar.")
        voice.engine = lambda: "fake"
        self.audio = self.dir / "note.m4a"
        self.audio.write_bytes(b"fake")

    def tearDown(self):
        import voice
        voice.transcribe, voice.engine = self._t, self._e
        super().tearDown()

    def test_offline_rules_and_privacy(self):
        import reminders
        import store
        import voice
        store.add_never_rule("health")
        r = voice.process(self.audio)
        self.assertEqual(r["private_sentences_dropped"], 1)
        self.assertEqual([x["text"] for x in reminders.open_items()], ["Tune the guitar"])

    def test_ai_never_sees_private_sentence(self):
        import ai
        import store
        import voice
        store.add_never_rule("health")
        fake = self.dir / "claude.py"
        fake.write_text("import sys, json\np = sys.stdin.read()\nopen(sys.argv[0] + '.prompt', 'w', "
                        "encoding='utf-8').write(p)\nprint(json.dumps({'add': [{'text': 'User is learning the "
                        "cello', 'kind': 'fact', 'confidence': 0.9}], 'episode': 'Recorded a note.'}))\n")
        cfg = json.loads((self.dir / "config.json").read_text())
        cfg["ai_extract"] = True
        (self.dir / "config.json").write_text(json.dumps(cfg))
        orig = ai.claude_cmd
        ai.claude_cmd = lambda: [sys.executable, str(fake)]
        try:
            voice.process(self.audio)
        finally:
            ai.claude_cmd = orig
        prompt = (self.dir / "claude.py.prompt").read_text(encoding="utf-8")
        self.assertIn("cello", prompt)
        self.assertNotIn("health has been bad", prompt)
        self.assertEqual(store.open_memory().items[0].text, "User is learning the cello")

    def test_inbox_moves_processed_files(self):
        import voice
        (voice.inbox() / "a.mp3").write_bytes(b"x")
        self.assertTrue(voice.pending())
        voice.process_inbox()
        self.assertFalse(voice.pending())
        self.assertEqual(len(list((voice.inbox() / "done").iterdir())), 1)

    def test_no_whisper_keeps_files(self):
        import voice
        voice.engine = lambda: None
        voice.transcribe = self._t
        (voice.inbox() / "a.mp3").write_bytes(b"x")
        out = voice.process_inbox()
        self.assertIn("No local Whisper", out[0]["error"])
        self.assertTrue(voice.pending())


if __name__ == "__main__":
    unittest.main()
