import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "tiered-memory" / "scripts"))

try:
    import ui_theme
except ImportError:  # no tkinter on this Python
    ui_theme = None

TABS = ("memories", "sessions", "reminders", "goals", "timeline", "insights", "never-save", "activity")


@unittest.skipIf(ui_theme is None, "tkinter not available")
class UiThemeTest(unittest.TestCase):
    def test_all_five_themes_load(self):
        self.assertEqual(ui_theme.names(), ["light", "dark", "terracotta", "pine", "violet-dusk"])
        for n in ui_theme.names():
            t = ui_theme.load(n)
            pal = ui_theme.palette(t)
            for k in ("long", "medium", "grey", "short", "bar", "timeline"):
                self.assertIn(k, pal)
            self.assertTrue(all(v.startswith("#") for v in pal["timeline"].values()))

    def test_unknown_theme_falls_back_to_light(self):
        self.assertEqual(ui_theme.load("no-such-theme")["id"], "light")

    def test_pictures_exist_for_every_theme_and_scale(self):
        png = ui_theme.UI / "png"
        for n in ui_theme.names():
            for s in (16, 32, 48, 64):
                self.assertTrue((png / "branding" / f"mark-{n}-{s}.png").exists())
            for tab in TABS:
                for suf in ("", "@15", "@2"):
                    self.assertTrue((png / "illustrations" / n / f"{tab}{suf}.png").exists(), (n, tab, suf))
        for v in ("default", "on-dark"):
            for tab in TABS + ("settings",):
                self.assertTrue((png / "icons" / v / f"{tab}.png").exists())


if __name__ == "__main__":
    unittest.main()
