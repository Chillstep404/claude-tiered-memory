"""Themes, icons and pictures for the Memory app (memory_app.pyw).

The assets live in ../ui: theme colours in ui/themes/*.json, and the SVG icons,
logo, header artwork and empty-state pictures pre-rendered to PNG in ui/png (Tk 8.6 cannot read
SVG). Everything here is stdlib tkinter; a missing file just means no picture.
"""
from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from tkinter import ttk

UI = Path(__file__).resolve().parent.parent / "ui"
ORDER = ("light", "dark", "terracotta", "pine", "violet-dusk")
DEFAULT = "light"
FONT = ("Segoe UI", 10)
HEADING_FONT = ("Georgia", 17)


def names() -> list[str]:
    found = {p.stem for p in (UI / "themes").glob("*.json")}
    return [n for n in ORDER if n in found] + sorted(found - set(ORDER))


def load(name: str) -> dict:
    try:
        t = json.loads((UI / "themes" / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        t = json.loads((UI / "themes" / f"{DEFAULT}.json").read_text(encoding="utf-8"))
        name = DEFAULT
    t["id"] = name
    return t


def label(name: str) -> str:
    try:
        return load(name)["name"]
    except Exception:
        return name.replace("-", " ").title()


def is_dark(theme: dict) -> bool:
    # README: the on-dark icons go with Dark, Pine and Violet Dusk.
    return theme.get("colorScheme") == "dark" or theme["id"] in ("pine", "violet-dusk")


def palette(theme: dict) -> dict:
    """Semantic colours the app uses for rows, charts and labels."""
    c = theme["colors"]
    third = c["chart-3"] if c["chart-3"].lower() != c["success"].lower() else c["muted"]
    return {
        "long": c["success"], "medium": c["text"], "grey": c["muted"], "short": third,
        "conflict_bg": c["tint"], "flagged_bg": c["selected"], "dim": c["disabled-text"],
        "warn": c["accent"], "ok": c["success"], "bad": c["danger"], "muted": c["muted"],
        "bar": c["chart-1"], "bar_peak": c["chart-2"], "bar_empty": c["border"], "chart_bg": c["surface"], "text": c["text"],
        "timeline": {"learned": c["accent"], "again": third, "promoted": c["success"], "grey": c["muted"],
                     "forgotten": c["danger"], "merged": third, "session": c["chart-1"],
                     "goal": c["success"], "reminder": c["muted"], "privacy": c["muted"], "backup": c["muted"]},
    }


def scale(root: tk.Misc) -> float:
    """Screen scale (1.0 at 96 dpi) so pictures match Windows display scaling."""
    try:
        return max(1.0, root.winfo_fpixels("1i") / 96.0)
    except tk.TclError:
        return 1.0


def _suffix(root: tk.Misc) -> str:
    s = scale(root)
    return "@2" if s >= 1.75 else "@15" if s >= 1.25 else ""


class Images:
    """Loads and keeps PhotoImages (Tk drops images that Python stops referencing)."""

    def __init__(self, root: tk.Misc):
        self.root = root
        self._cache: dict[str, tk.PhotoImage] = {}

    def _get(self, path: Path) -> tk.PhotoImage | None:
        key = str(path)
        if key not in self._cache:
            if not path.exists():
                return None
            try:
                self._cache[key] = tk.PhotoImage(master=self.root, file=key)
            except tk.TclError:
                return None
        return self._cache[key]

    def icon(self, theme: dict, name: str) -> tk.PhotoImage | None:
        variant = "on-dark" if is_dark(theme) else "default"
        return self._get(UI / "png" / "icons" / variant / f"{name}{_suffix(self.root)}.png")

    def picture(self, theme: dict, name: str) -> tk.PhotoImage | None:
        return self._get(UI / "png" / "illustrations" / theme["id"] / f"{name}{_suffix(self.root)}.png")

    def header(self, theme: dict) -> tk.PhotoImage | None:
        return self._get(UI / "png" / "headers" / f"{theme['id']}{_suffix(self.root)}.png")

    def claudia_tab(self, tab: str) -> tk.PhotoImage | None:
        return self._get(UI / "png" / "claudia-tabs" / f"{tab}{_suffix(self.root)}.png")

    def claudia(self, pose: int = 0) -> tk.PhotoImage | None:
        stem = f"claudia-{pose:02d}" if pose else "claudia"
        return self._get(UI / "png" / "branding" / f"{stem}{_suffix(self.root)}.png")

    def mark(self, theme: dict, size: int) -> tk.PhotoImage | None:
        return self._get(UI / "png" / "branding" / f"mark-{theme['id']}-{size}.png")


def apply(root: tk.Tk, theme: dict) -> None:
    """Style every ttk widget class (and the plain tk widgets in the window) with the theme."""
    c, m = theme["colors"], theme.get("metricsPx", {})
    pad = m.get("space-unit", 4)
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(background=c["canvas"])

    style.configure(".", background=c["canvas"], foreground=c["text"], fieldbackground=c["surface"],
                    bordercolor=c["border"], lightcolor=c["canvas"], darkcolor=c["canvas"],
                    troughcolor=c["canvas"], focuscolor=c["focus"], selectbackground=c["selected"],
                    selectforeground=c["text"], insertcolor=c["text"], arrowcolor=c["muted"], font=FONT)
    style.map(".", foreground=[("disabled", c["disabled-text"])])
    style.configure("TFrame", background=c["canvas"])
    style.configure("Header.TFrame", background=c["canvas"])
    style.configure("TLabel", background=c["canvas"], foreground=c["text"])
    style.configure("Muted.TLabel", foreground=c["muted"])
    style.configure("Big.TLabel", font=("Segoe UI", 11, "bold"))
    style.configure("Heading.TLabel", font=HEADING_FONT, foreground=c["text"])
    style.configure("Empty.TLabel", background=c["surface"], foreground=c["muted"], justify="center",
                    font=("Segoe UI", 10))

    btn = dict(padding=(pad * 3, pad + 1), relief="solid", borderwidth=1, width=-4, focusthickness=m.get("focus-width", 2))
    style.configure("TButton", background=c["surface"], foreground=c["text"], bordercolor=c["control-border"],
                    lightcolor=c["surface"], darkcolor=c["surface"], **btn)
    style.map("TButton",
              background=[("disabled", c["disabled-fill"]), ("pressed", c["selected"]), ("active", c["tint"])],
              lightcolor=[("pressed", c["selected"]), ("active", c["tint"])],
              darkcolor=[("pressed", c["selected"]), ("active", c["tint"])],
              bordercolor=[("focus", c["focus"]), ("disabled", c["disabled-fill"])],
              foreground=[("disabled", c["disabled-text"])])
    for name, bg, fg, hover, pressed in (("Accent", c["accent"], c["on-accent"], c["hover"], c["pressed"]),
                                         ("Danger", c["danger"], c["on-danger"], c["danger-hover"],
                                          c["danger-pressed"])):
        style.configure(f"{name}.TButton", background=bg, foreground=fg, bordercolor=bg, lightcolor=bg,
                        darkcolor=bg, **btn)
        style.map(f"{name}.TButton",
                  background=[("disabled", c["disabled-fill"]), ("pressed", pressed), ("active", hover)],
                  lightcolor=[("pressed", pressed), ("active", hover)],
                  darkcolor=[("pressed", pressed), ("active", hover)],
                  bordercolor=[("focus", c["focus"]), ("disabled", c["disabled-fill"])],
                  foreground=[("disabled", c["disabled-text"])])

    style.configure("TNotebook", background=c["canvas"], bordercolor=c["border"], tabmargins=(0, 0, 0, 0),
                    lightcolor=c["canvas"], darkcolor=c["canvas"])
    style.configure("TNotebook.Tab", background=c["canvas"], foreground=c["muted"], bordercolor=c["canvas"],
                    lightcolor=c["canvas"], darkcolor=c["canvas"], padding=(pad * 3, pad + 2), font=FONT)
    style.map("TNotebook.Tab",
              background=[("selected", c["tint"]), ("active", c["raised"])],
              foreground=[("selected", c["text"]), ("active", c["text"])],
              bordercolor=[("selected", c["accent"])],
              lightcolor=[("selected", c["tint"])], darkcolor=[("selected", c["tint"])],
              expand=[("selected", (0, 0, 0, 0))])

    rowh = max(26, int(26 * scale(root)))
    style.configure("Treeview", background=c["surface"], fieldbackground=c["surface"], foreground=c["text"],
                    bordercolor=c["border"], lightcolor=c["surface"], darkcolor=c["surface"], rowheight=rowh)
    style.map("Treeview", background=[("selected", c["selected"])], foreground=[("selected", c["text"])])
    style.configure("Treeview.Heading", background=c["raised"], foreground=c["muted"], bordercolor=c["border"],
                    lightcolor=c["raised"], darkcolor=c["raised"], relief="flat", padding=(pad * 2, pad))
    style.map("Treeview.Heading", background=[("active", c["tint"])], foreground=[("active", c["text"])])

    field = dict(fieldbackground=c["surface"], foreground=c["text"], bordercolor=c["control-border"],
                 lightcolor=c["surface"], darkcolor=c["surface"], insertcolor=c["text"], padding=pad,
                 arrowcolor=c["muted"], background=c["raised"])
    for w in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(w, **field)
        style.map(w, bordercolor=[("focus", c["focus"])], lightcolor=[("focus", c["focus"])],
                  fieldbackground=[("readonly", c["surface"]), ("disabled", c["disabled-fill"])],
                  foreground=[("disabled", c["disabled-text"])],
                  selectbackground=[("readonly", c["surface"])], selectforeground=[("readonly", c["text"])],
                  background=[("active", c["tint"]), ("pressed", c["selected"])],
                  arrowcolor=[("disabled", c["disabled-text"])])
    root.option_add("*TCombobox*Listbox.background", c["surface"])
    root.option_add("*TCombobox*Listbox.foreground", c["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["selected"])
    root.option_add("*TCombobox*Listbox.selectForeground", c["text"])
    root.option_add("*TCombobox*Listbox.font", FONT)

    for w in ("TCheckbutton", "TRadiobutton"):
        style.configure(w, background=c["canvas"], foreground=c["text"], indicatorbackground=c["surface"],
                        indicatorforeground=c["accent"], upperbordercolor=c["control-border"],
                        lowerbordercolor=c["control-border"], focuscolor=c["focus"])
        style.map(w, background=[("active", c["canvas"])],
                  indicatorbackground=[("selected", c["tint"]), ("pressed", c["selected"])])

    style.configure("TLabelframe", background=c["canvas"], bordercolor=c["border"], lightcolor=c["canvas"],
                    darkcolor=c["canvas"])
    style.configure("TLabelframe.Label", background=c["canvas"], foreground=c["muted"])
    style.configure("TScrollbar", background=c["raised"], troughcolor=c["canvas"], bordercolor=c["border"],
                    lightcolor=c["raised"], darkcolor=c["raised"], arrowcolor=c["muted"])
    style.map("TScrollbar", background=[("pressed", c["selected"]), ("active", c["tint"])])
    style.configure("TPanedwindow", background=c["canvas"])
    style.configure("Sash", sashthickness=6, gripcount=0, background=c["canvas"], lightcolor=c["canvas"],
                    bordercolor=c["canvas"])
    style.configure("TSeparator", background=c["border"])

    _plain_widgets(root, c)


def _plain_widgets(w: tk.Misc, c: dict) -> None:
    """tk.Text / tk.Canvas / tk.Listbox don't follow ttk styles: colour them directly."""
    for child in w.winfo_children():
        if isinstance(child, tk.Text):
            child.configure(background=c["surface"], foreground=c["text"], insertbackground=c["text"],
                            selectbackground=c["selected"], selectforeground=c["text"], relief="flat",
                            highlightthickness=1, highlightbackground=c["border"], highlightcolor=c["focus"],
                            borderwidth=0, padx=8, pady=6)
        elif isinstance(child, tk.Canvas):
            child.configure(background=c["surface"], highlightthickness=0)
        elif isinstance(child, tk.Listbox):
            child.configure(background=c["surface"], foreground=c["text"], selectbackground=c["selected"],
                            selectforeground=c["text"])
        _plain_widgets(child, c)
