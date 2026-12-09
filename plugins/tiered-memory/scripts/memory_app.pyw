"""Memory app: a desktop window for seeing and managing everything tiered memory knows.

Double-click this file (or run `pythonw memory_app.pyw`). Uses only Python's built-in tkinter.
Tabs:
  Memories    search (by meaning when the model is downloaded), filter, edit, confirm, lock, delete, add
  Sessions    a short summary of each past session, searchable
  Reminders   things Claude should bring up in a later session
  Goals       what you're working towards, with progress notes
  Timeline    day by day: what was learned, said again, promoted, forgotten
  Insights    what the nightly "dreaming" pass noticed across your memories
  Never save  privacy rules: topics, words or phrases that must never be saved
  Activity    what the memory has been doing (activity.log)
  Settings    background AI, cleanup, never-save sensitivity, data folder
The list refreshes by itself when Claude changes the memory in another window.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import backup  # noqa: E402
import episodes  # noqa: E402
import goals  # noqa: E402
import mood  # noqa: E402
import reminders  # noqa: E402
import dream  # noqa: E402
import timeline  # noqa: E402
import ui_theme  # noqa: E402
import store  # noqa: E402
from tiered_memory import GLOBAL, GREY, KINDS, LONG, MEDIUM, SHORT, Blocked, norm_scope  # noqa: E402



def _plugin_version() -> str:
    """The installed plugin's version, read from plugin.json so the app never shows a stale number."""
    try:
        meta = json.loads((HERE.parent / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        return str(meta.get("version") or "?")
    except (OSError, ValueError):
        return "?"


VERSION = _plugin_version()
TIER_ORDER = {LONG: 0, MEDIUM: 1, GREY: 2, SHORT: 3}
FILTERS = ("All", "Long", "Medium", "Grey", "Short", "Locked", "Flagged")
REFRESH_MS = 2000
CLAUDIA_POSES = 8
CLAUDIA_ROTATION_MS = 30_000


def _when(ts: float) -> str:
    d = time.time() - ts
    if d < 90:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 86400 * 30:
        return f"{int(d // 86400)} d ago"
    return time.strftime("%Y-%m-%d", time.localtime(ts))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"Memory v{VERSION}")
        self.geometry("1220x780")
        self.minsize(760, 480)
        self._file_sig = None
        self._mem = None            # read-only snapshot shown in the list
        self._meaning = None        # snapshot with meaning search attached (built on first search)
        self.selected: str | None = None
        self.dirty = False          # detail editor has unsaved changes

        self.images = ui_theme.Images(self)
        self.theme = ui_theme.load(store.config().get("ui_theme") or ui_theme.DEFAULT)
        self.pal = ui_theme.palette(self.theme)
        self._empty: dict[str, tuple] = {}
        ui_theme.apply(self, self.theme)
        self._build_header()
        self.banner = tk.Canvas(self, height=0, highlightthickness=0, borderwidth=0, takefocus=False)
        self.banner_item = self.banner.create_image(0, 0, anchor="n")
        self.tab_art = self.banner.create_image(0, 0, anchor="ne")
        self.banner_caption_bg = self.banner.create_rectangle(0, 0, 0, 0, width=0, state="hidden")
        self.banner_caption = self.banner.create_text(
            0, 0, anchor="w", text="memory working as intended",
            font=("Segoe UI", 10, "bold"), state="hidden",
        )
        self.banner.bind("<Configure>", self._center_banner)
        self._update_banner()


        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.nb = nb
        self._build_memories(nb)
        self._build_sessions(nb)
        self._build_reminders(nb)
        self._build_goals(nb)
        self._build_timeline(nb)
        self._build_insights(nb)
        self._build_never(nb)
        self._build_activity(nb)
        self._build_settings(nb)
        nb.bind("<<NotebookTabChanged>>", lambda e: self._tab_changed())

        self.status = ttk.Label(self, anchor="w", style="Muted.TLabel")
        self.status.pack(fill="x", padx=10, pady=(0, 6))
        self.bind("<Control-f>", lambda e: (self.nb.select(0), self.q.focus_set()))
        self.bind("<F5>", lambda e: self.reload(force=True))
        self.reload(force=True)
        self.set_theme(self.theme["id"], save=False)
        self.after(REFRESH_MS, self._tick)

    # ------------------------------------------------------------ look
    TAB_ICONS = {"Memories": "memories", "Sessions": "sessions", "Reminders": "reminders", "Goals": "goals",
                 "Timeline": "timeline", "Insights": "insights", "Never save": "never-save",
                 "Activity": "activity", "Settings": "settings"}

    def _build_header(self):
        h = ttk.Frame(self, style="Header.TFrame", padding=(14, 10, 14, 8))
        h.pack(fill="x")
        self.h_mark = ttk.Label(h)
        self.h_mark.pack(side="left")
        ttk.Label(h, text="Memory", style="Heading.TLabel").pack(side="left", padx=(10, 6))
        ttk.Label(h, text=f"v{VERSION}", style="Muted.TLabel").pack(side="left", pady=(6, 0))
        self.theme_names = {ui_theme.label(n): n for n in ui_theme.names()}
        self.theme_var = tk.StringVar(value=ui_theme.label(self.theme["id"]))
        portrait = self.images.claudia()
        if portrait is not None:
            self.claudia_badge = ttk.Label(h, text="Claudia", image=portrait, compound="left", padding=(6, 0))
            self.claudia_badge.pack(side="right", padx=(12, 0))
            self._claudia_pose = 0
            self.after(CLAUDIA_ROTATION_MS, self._rotate_claudia)
        box = ttk.Combobox(h, textvariable=self.theme_var, values=list(self.theme_names), width=12,
                           state="readonly")
        box.pack(side="right")
        box.bind("<<ComboboxSelected>>", lambda e: self.set_theme(self.theme_names[self.theme_var.get()]))
        ttk.Label(h, text="Theme").pack(side="right", padx=6)

    def _rotate_claudia(self):
        self._claudia_pose = self._claudia_pose % CLAUDIA_POSES + 1
        portrait = self.images.claudia(self._claudia_pose)
        if portrait is not None:
            self.claudia_badge.configure(image=portrait)
        self.after(CLAUDIA_ROTATION_MS, self._rotate_claudia)

    def _center_banner(self, event):
        self._position_banner(event.width, event.height)

    def _position_banner(self, width, height):
        self.banner.coords(self.banner_item, width / 2, 0)
        self.banner.coords(self.tab_art, width, 0)
        self.banner.coords(self.banner_caption, 25, height / 2)
        text_bounds = self.banner.bbox(self.banner_caption)
        if text_bounds:
            x0, y0, x1, y1 = text_bounds
            self.banner.coords(self.banner_caption_bg, x0 - 10, y0 - 5, x1 + 10, y1 + 5)

    def _update_tab_art(self):
        tab = self._current_tab() if hasattr(self, "nb") else "Memories"
        key = self.TAB_ICONS.get(tab)
        photo = self.images.claudia_tab(key) if key else None
        self.banner.itemconfigure(self.tab_art, image=photo or "")
        caption = "normal" if photo and key in ("memories", "insights", "activity") else "hidden"
        colors = self.theme["colors"]
        self.banner.itemconfigure(self.banner_caption, state=caption, fill=colors["text"])
        self.banner.itemconfigure(self.banner_caption_bg, state=caption, fill=colors["surface"])
        self._position_banner(self.banner.winfo_width(), int(self.banner["height"]))

    def _update_banner(self):
        image = self.images.header(self.theme)
        self.banner.itemconfigure(self.banner_item, image=image or "")
        if image is None:
            self.banner.pack_forget()
            return
        self.banner.configure(height=image.height(), background=self.theme["colors"]["canvas"])
        self._update_tab_art()
        if not self.banner.winfo_manager():
            before = {"before": self.nb} if hasattr(self, "nb") else {}
            self.banner.pack(fill="x", padx=12, pady=(0, 9), **before)

    def set_theme(self, name: str, save: bool = True):
        """Switch the whole app to another theme (and remember it in config.json)."""
        self.theme = ui_theme.load(name)
        self.pal = ui_theme.palette(self.theme)
        ui_theme.apply(self, self.theme)
        self._update_banner()
        self.theme_var.set(self.theme["name"])
        icons = [i for i in (self.images.mark(self.theme, s) for s in (64, 48, 32, 16)) if i]
        if icons:
            try:
                self.iconphoto(True, *icons)
            except tk.TclError:
                pass
        big = 48 if ui_theme.scale(self) >= 1.4 else 32
        self.h_mark.configure(image=self.images.mark(self.theme, big) or "")
        for i in range(self.nb.index("end")):
            key = self.nb.tab(i, "text").strip()
            img = self.images.icon(self.theme, self.TAB_ICONS.get(key, ""))
            self.nb.tab(i, image=img or "", compound="left")
        self._apply_colors()
        for key, (lbl, _w, _t) in self._empty.items():
            lbl.configure(image=self.images.picture(self.theme, key) or "")
        self._draw_chart()
        if save:
            p = store.data_dir() / "config.json"
            cfg = store.config()
            cfg["ui_theme"] = self.theme["id"]
            p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            self.status.config(text=f"Theme: {self.theme['name']}.")

    def _apply_colors(self):
        pal = self.pal
        for t in (LONG, MEDIUM, GREY, SHORT):
            self.tree.tag_configure(t, foreground=pal[t])
        self.tree.tag_configure("conflict", background=pal["conflict_bg"])
        self.tree.tag_configure("flagged", background=pal["flagged_bg"])
        self.sess.tag_configure("rough", foreground=pal["muted"])
        self.rem.tag_configure("done", foreground=pal["dim"])
        self.goal_tree.tag_configure("finished", foreground=pal["dim"])
        for k, col in pal["timeline"].items():
            self.tl.tag_configure(k, foreground=col)
        self.ins.tag_configure("open", foreground=pal["warn"])
        self.ins.tag_configure("confirmed", foreground=pal["ok"])
        self.ins.tag_configure("gone", foreground=pal["dim"])

    def _empty_state(self, key: str, widget: tk.Misc, text: str):
        """A picture + line shown in the middle of an empty list."""
        lbl = ttk.Label(widget, text=text, style="Empty.TLabel", compound="top", anchor="center", justify="center",
                        image=self.images.picture(self.theme, key) or "")
        self._empty[key] = (lbl, widget, text)

    def _show_empty(self, key: str, empty: bool, text: str | None = None):
        lbl, widget, default = self._empty[key]
        if empty:
            lbl.configure(text=text or default)
            lbl.place(in_=widget, relx=0.5, rely=0.5, anchor="center")
            lbl.lift()
        else:
            lbl.place_forget()

    # ------------------------------------------------------------ memories tab
    def _build_memories(self, nb):
        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="  Memories  ")

        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Search").pack(side="left")
        self.q = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.q, width=30)
        e.pack(side="left", padx=6)
        e.bind("<Return>", lambda ev: self.fill())
        e.bind("<Escape>", lambda ev: (self.q.set(""), self.fill()))
        ttk.Button(top, text="Search", command=self.fill).pack(side="left")
        self.filter = tk.StringVar(value="All")
        for name in FILTERS:
            ttk.Radiobutton(top, text=name, value=name, variable=self.filter,
                            command=self.fill).pack(side="left", padx=4)
        ttk.Button(top, text="Refresh", command=lambda: self.reload(force=True)).pack(side="right")
        self.proj = tk.StringVar(value="All projects")
        self.proj_box = ttk.Combobox(top, textvariable=self.proj, width=18, state="readonly",
                                     values=("All projects", "Global only"))
        self.proj_box.pack(side="right", padx=6)
        self.proj_box.bind("<<ComboboxSelected>>", lambda e: self.fill())

        pane = ttk.PanedWindow(f, orient="vertical")
        pane.pack(fill="both", expand=True, pady=6)

        tf = ttk.Frame(pane)
        cols = ("lock", "tier", "kind", "text", "scope", "days", "strength", "conf", "seen")
        self.tree = ttk.Treeview(tf, columns=cols, show="headings", selectmode="browse")
        heads = {"lock": ("", 32), "tier": ("Tier", 70), "kind": ("Kind", 90), "text": ("Memory", 520),
                 "scope": ("Project", 100), "days": ("Days", 50), "strength": ("Strength", 70),
                 "conf": ("Sure", 50), "seen": ("Last seen", 95)}
        for c in cols:
            title, w = heads[c]
            self.tree.heading(c, text=title, command=lambda c=c: self._sort(c))
            self.tree.column(c, width=w, stretch=(c == "text"),
                             anchor="w" if c in ("text", "kind", "scope", "seen") else "center")
        sb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self._empty_state("memories", self.tree, "No memories yet.\nThey appear here as you chat with Claude.")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._select())
        self.tree.bind("<Delete>", lambda e: self.delete())
        pane.add(tf, weight=3)
        self._sort_col, self._sort_rev = None, False

        # detail editor
        d = ttk.LabelFrame(pane, text="Selected memory", padding=6)
        self.text = tk.Text(d, height=3, wrap="word", font=("Segoe UI", 10), undo=True)
        self.text.grid(row=0, column=0, columnspan=8, sticky="nsew")
        self.text.bind("<<Modified>>", self._modified)
        self.v_tier, self.v_kind, self.v_scope = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ttk.Label(d, text="Tier").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Combobox(d, textvariable=self.v_tier, values=(LONG, MEDIUM, GREY), width=9,
                     state="readonly").grid(row=1, column=1, sticky="w")
        ttk.Label(d, text="Kind").grid(row=1, column=2, sticky="e", padx=(10, 2))
        ttk.Combobox(d, textvariable=self.v_kind, values=KINDS, width=11,
                     state="readonly").grid(row=1, column=3, sticky="w")
        ttk.Label(d, text="Project").grid(row=1, column=4, sticky="e", padx=(10, 2))
        self.scope_box = ttk.Combobox(d, textvariable=self.v_scope, width=16, values=(GLOBAL,))
        self.scope_box.grid(row=1, column=5, sticky="w")
        for v in (self.v_tier, self.v_kind, self.v_scope):
            v.trace_add("write", lambda *a: self._set_dirty(True))
        btns = ttk.Frame(d)
        btns.grid(row=1, column=6, columnspan=2, sticky="e")
        self.b_save = ttk.Button(btns, text="Save", command=self.save, style="Accent.TButton")
        self.b_confirm = ttk.Button(btns, text="✓ Confirm", command=self.confirm)
        self.b_lock = ttk.Button(btns, text="🔒 Lock", command=self.toggle_lock)
        self.b_delete = ttk.Button(btns, text="Delete", command=self.delete, style="Danger.TButton")
        for b in (self.b_save, self.b_confirm, self.b_lock, self.b_delete):
            b.pack(side="left", padx=2)
        self.info = ttk.Label(d, style="Muted.TLabel", wraplength=900, justify="left")
        self.info.grid(row=2, column=0, columnspan=8, sticky="w")
        d.columnconfigure(5, weight=1)
        d.rowconfigure(0, weight=1)
        pane.add(d, weight=1)

        add = ttk.Frame(f)
        add.pack(fill="x")
        ttk.Label(add, text="Add a memory").pack(side="left")
        self.new_text = tk.StringVar()
        ne = ttk.Entry(add, textvariable=self.new_text)
        ne.pack(side="left", fill="x", expand=True, padx=6)
        ne.bind("<Return>", lambda e: self.add())
        self.new_kind = tk.StringVar(value="fact")
        ttk.Combobox(add, textvariable=self.new_kind, values=KINDS, width=11,
                     state="readonly").pack(side="left")
        self.new_lock = tk.BooleanVar()
        ttk.Checkbutton(add, text="Lock", variable=self.new_lock).pack(side="left", padx=6)
        ttk.Button(add, text="Add", command=self.add, style="Accent.TButton").pack(side="left")
        ttk.Button(add, text="🎤 Voice note…", command=self.voice_note).pack(side="left", padx=(6, 0))
        self._show_detail(None)

    def voice_note(self):
        import voice
        if not voice.engine():
            messagebox.showinfo("Voice notes", "Voice notes are transcribed on this computer with Whisper, which "
                                               "isn't installed yet. Install it once with:\n\n"
                                               "python -m pip install faster-whisper")
            return
        p = filedialog.askopenfilename(title="Pick a voice note", filetypes=[
            ("Audio", " ".join("*" + x for x in voice.AUDIO)), ("All files", "*.*")])
        if not p:
            return
        import ai
        ai.spawn("voice", p)
        self.status.config(text=f"Transcribing {Path(p).name} on this computer… new memories show up here "
                                "in a minute or two.")

    def _modified(self, _e=None):
        if self.text.edit_modified():
            self._set_dirty(True)
            self.text.edit_modified(False)

    def _set_dirty(self, v: bool):
        if getattr(self, "_loading_detail", False):
            return
        self.dirty = v and self.selected is not None
        self.b_save.state(["!disabled"] if self.dirty else ["disabled"])

    # ------------------------------------------------------------ data
    def _sig(self):
        p = store.memory_path()
        try:
            st = p.stat()
            return (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            return None

    def reload(self, force=False):
        sig = self._sig()
        if not force and sig == self._file_sig:
            return
        self._file_sig = sig
        self._mem = store.open_memory()
        self._mem.consolidate(save=False)        # show current strengths (not saved)
        self._meaning = None
        self.fill()

    def _search(self, q: str):
        mem = self._mem
        if self._meaning is None:
            try:
                with store.memory(write=False) as m:   # attaches meaning search when available
                    m.consolidate(save=False)
                    self._meaning = m
            except Exception:
                self._meaning = mem
        mem = self._meaning
        hits = mem.recall(q, k=300, reinforce=False, tiers=(LONG, MEDIUM, GREY, SHORT))
        low = q.lower()
        seen = {m.id for m in hits}
        hits += [m for m in mem.items if low in m.text.lower() and m.id not in seen]
        return hits

    def fill(self):
        if self._mem is None:
            return
        q = self.q.get().strip()
        items = self._search(q) if q else sorted(
            self._mem.items, key=lambda m: (TIER_ORDER.get(m.tier, 9), not m.locked, -m.importance, -m.last_seen))
        projects = ["All projects", "Global only"] + self._mem.projects()
        if list(self.proj_box["values"]) != projects:
            self.proj_box["values"] = projects
        pj = self.proj.get()
        if pj == "Global only":
            items = [m for m in items if m.scope == GLOBAL]
        elif pj != "All projects":
            items = [m for m in items if m.scope == pj]
        flt = self.filter.get()
        if flt == "Locked":
            items = [m for m in items if m.locked]
        elif flt == "Flagged":
            items = [m for m in items if m.review]
        elif flt != "All":
            items = [m for m in items if m.tier == flt.lower()]
        if self._sort_col:
            key = {"lock": lambda m: m.locked, "tier": lambda m: TIER_ORDER.get(m.tier, 9),
                   "kind": lambda m: m.kind, "text": lambda m: m.text.lower(), "scope": lambda m: m.scope,
                   "days": lambda m: len(m.mentions), "strength": lambda m: m.strength,
                   "conf": lambda m: m.confidence, "seen": lambda m: m.last_seen}[self._sort_col]
            items = sorted(items, key=key, reverse=self._sort_rev)
        self.tree.delete(*self.tree.get_children())
        for m in items:
            tags = [m.tier] + (["conflict"] if m.conflicts_with else []) + (["flagged"] if m.review else [])
            self.tree.insert("", "end", iid=m.id, tags=tags, values=(
                "🔒" if m.locked else ("⚠" if m.review else ""), m.tier, m.kind if m.tier != SHORT else "chat",
                m.text, "" if m.scope == GLOBAL else m.scope, len(m.mentions),
                f"{m.strength:.0%}", f"{m.confidence:.0%}", _when(m.last_seen)))
        searching = bool(self.q.get().strip()) or self.filter.get() != "All" or self.proj.get() != "All projects"
        self._show_empty("memories", not items, "Nothing matches." if searching else None)
        if self.selected and self.tree.exists(self.selected):
            self.tree.selection_set(self.selected)
            self.tree.see(self.selected)
        elif self.selected and not self.dirty:
            self._show_detail(None)
        s = self._mem.stats()
        locked = sum(1 for m in self._mem.items if m.locked)
        rules = len(self._mem.never)
        paused = "⏸ MEMORY PAUSED (Settings)   ·   " if store.config().get("paused") else ""
        self.status.config(text=f"{paused}{len(items)} shown   ·   long {s[LONG]} · medium {s[MEDIUM]} · grey {s[GREY]} · "
                                f"chat {s[SHORT]} · locked {locked} · never-save rules {rules}   ·   "
                                f"{store.memory_path()}")

    def _sort(self, col):
        self._sort_rev = not self._sort_rev if self._sort_col == col else col in ("days", "strength", "conf", "seen", "lock")
        self._sort_col = col
        self.fill()

    def _select(self):
        sel = self.tree.selection()
        if not sel:
            return
        if self.dirty and sel[0] != self.selected:
            if messagebox.askyesno("Unsaved changes", "Save your changes to the previous memory first?"):
                self.save()
        m = self._mem.get(sel[0]) if self._mem else None
        self._show_detail(m)

    def _show_detail(self, m):
        self._loading_detail = True
        self.selected = m.id if m else None
        self.text.config(state="normal")
        self.text.delete("1.0", "end")
        if m:
            self.text.insert("1.0", m.text)
            self.v_tier.set(m.tier if m.tier != SHORT else "")
            self.v_kind.set(m.kind)
            self.v_scope.set(m.scope)
            self.scope_box["values"] = [GLOBAL] + self._mem.projects()
            rival = self._mem.get(m.conflicts_with) if m.conflicts_with else None
            bits = [f"Said on {len(m.mentions)} day(s): {', '.join(m.mentions[-6:])}",
                    f"looked up {m.uses}×", f"source {m.source}", f"importance {m.importance:.0%}",
                    f"created {time.strftime('%Y-%m-%d', time.localtime(m.created))}", f"id {m.id}"]
            info = " · ".join(bits)
            if rival:
                info += f"\nContradicts: {rival.text}"
            if m.review:
                info += ("\n⚠ Flagged: this tells Claude who to be or how to act instead of describing you, so "
                         "Claude won't follow it. Confirm or Lock it if you really want it; otherwise Delete it.")
            if m.locked:
                info += "\nLocked: never fades, isn't changed by cleanup, and Claude can't forget it."
            self.info.config(text=info)
            self.b_lock.config(text="🔓 Unlock" if m.locked else "🔒 Lock")
            for b in (self.b_lock, self.b_delete, self.b_confirm):
                b.state(["!disabled"])
            if m.tier == SHORT:
                self.b_lock.state(["disabled"])
                self.b_confirm.state(["disabled"])
        else:
            for v in (self.v_tier, self.v_kind, self.v_scope):
                v.set("")
            self.info.config(text="Pick a memory above to see and change it.")
            self.text.config(state="disabled")
            for b in (self.b_lock, self.b_delete, self.b_confirm):
                b.state(["disabled"])
        self.text.edit_modified(False)
        self._loading_detail = False
        self.dirty = False
        self.b_save.state(["disabled"])

    # ------------------------------------------------------------ actions
    def _write(self, fn):
        """Run fn(mem) under the memory lock, then refresh."""
        try:
            with store.memory(meaning=False) as mem:
                out = fn(mem)
        except Blocked as b:
            messagebox.showinfo("Not saved", f"That is on your never-save list ({b.rule}).")
            return None
        except Exception as e:
            messagebox.showerror("Memory", f"Couldn't save: {e}")
            return None
        self.reload(force=True)
        return out

    def save(self):
        mid = self.selected
        if not mid:
            return
        text = " ".join(self.text.get("1.0", "end").split())
        tier, kind, scope = self.v_tier.get(), self.v_kind.get(), norm_scope(self.v_scope.get())

        def fn(mem):
            m = mem.get(mid)
            if not m:
                return "gone"
            if text and text != m.text:
                if (rule := mem.blocked_by(text)):
                    raise Blocked(rule)
                mem.update(mid, text)
            if tier in (LONG, MEDIUM, GREY) and tier != m.tier:
                m.tier = tier
                if tier != GREY:
                    m.confidence = max(m.confidence, 0.8)
                    m.conflicts_with = None
            if kind in KINDS:
                m.kind = kind
            m.scope = scope
            m.source = "user"
            m.review = None
            return m.id
        self.dirty = False
        if self._write(fn) == "gone":
            messagebox.showinfo("Memory", "That memory no longer exists.")

    def confirm(self):
        mid = self.selected
        if mid:
            self._write(lambda mem: mem.confirm(mid, by_user=True))

    def toggle_lock(self):
        mid = self.selected
        if not mid:
            return

        def fn(mem):
            m = mem.get(mid)
            return mem.lock(mid, not m.locked) if m else None
        self._write(fn)
        if self._mem and (m := self._mem.get(mid)):
            self._show_detail(m)

    def delete(self):
        mid = self.selected
        m = self._mem.get(mid) if (mid and self._mem) else None
        if not m:
            return
        extra = "\n\nIt is locked." if m.locked else ""
        if not messagebox.askyesno("Delete memory", f"Delete this memory for good?\n\n{m.text}{extra}"):
            return
        self._write(lambda mem: mem.deny(mid, force=True))
        self._show_detail(None)

    def add(self):
        text = self.new_text.get().strip()
        if not text:
            return
        kind, lock = self.new_kind.get(), self.new_lock.get()

        def fn(mem):
            m = mem.remember(text, subject="user", source="user", confidence=0.95, kind=kind)
            if lock:
                mem.lock(m.id)
            mem.consolidate(save=False)
            return m.id
        mid = self._write(fn)
        if mid:
            self.new_text.set("")
            self.selected = mid
            self.fill()
            if self.tree.exists(mid):
                self.tree.selection_set(mid)

    # ------------------------------------------------------------ sessions tab
    def _build_sessions(self, nb):
        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="  Sessions  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Search").pack(side="left")
        self.sq = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.sq, width=40)
        e.pack(side="left", padx=6)
        e.bind("<Return>", lambda ev: self.fill_sessions())
        ttk.Button(top, text="Search", command=self.fill_sessions).pack(side="left")
        ttk.Button(top, text="Delete selected", command=self.delete_session).pack(side="right")
        self.sess = ttk.Treeview(f, columns=("date", "project", "summary"), show="headings")
        for c, t, w in (("date", "Date", 95), ("project", "Project", 120), ("summary", "What happened", 800)):
            self.sess.heading(c, text=t)
            self.sess.column(c, width=w, stretch=(c == "summary"))
        self.sess.pack(fill="both", expand=True, pady=6)
        self._empty_state("sessions", self.sess, "No session summaries yet.")
        self.sess.bind("<<TreeviewSelect>>", lambda e: self._show_session())
        self.sess_text = ttk.Label(f, wraplength=1000, justify="left")
        self.sess_text.pack(fill="x")

    def fill_sessions(self):
        q = self.sq.get().strip()
        enc = self._meaning.encode if (q and self._meaning is not None) else None
        found = episodes.search(q, limit=500, encode=enc)
        self._eps = {e["id"]: e for e in found}
        self.sess.delete(*self.sess.get_children())
        for e in found:
            self.sess.insert("", "end", iid=e["id"], tags=(e.get("source", ""),), values=(
                episodes.when(e), "" if e.get("scope") == GLOBAL else e.get("scope", ""), e["summary"]))
        self._show_empty("sessions", not found, "Nothing matches." if q else None)
        if not found:
            self.sess_text.config(text="No session summaries yet. They are written in the background "
                                       "as you chat (needs background fact picking on).")

    def _show_session(self):
        sel = self.sess.selection()
        if sel and (e := self._eps.get(sel[0])):
            start = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.get("started", 0)))
            end = time.strftime("%H:%M", time.localtime(e.get("ended", 0)))
            self.sess_text.config(text=f"{start} to {end} · {e.get('scope')}\n{e['summary']}")

    def delete_session(self):
        sel = self.sess.selection()
        if sel and messagebox.askyesno("Delete session summary", "Delete this session summary?"):
            episodes.delete(sel[0])
            self.fill_sessions()

    # ------------------------------------------------------------ reminders tab
    def _build_reminders(self, nb):
        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="  Reminders  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Remind me").pack(side="left")
        self.rem_text = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.rem_text, width=50)
        e.pack(side="left", padx=6)
        e.bind("<Return>", lambda ev: self.add_reminder())
        self.rem_when = tk.StringVar(value="next session")
        ttk.Combobox(top, textvariable=self.rem_when, width=14,
                     values=("next session", "tomorrow", "in 3 days", "next week", "friday")).pack(side="left")
        ttk.Button(top, text="Add", command=self.add_reminder, style="Accent.TButton").pack(side="left", padx=6)
        ttk.Button(top, text="Delete", command=self.delete_reminder).pack(side="right")
        ttk.Button(top, text="✓ Done", command=self.done_reminder).pack(side="right", padx=6)
        self.rem = ttk.Treeview(f, columns=("text", "due", "project", "shown", "status"), show="headings")
        for c, t, w in (("text", "Reminder", 520), ("due", "Due", 110), ("project", "Project", 110),
                        ("shown", "Shown", 60), ("status", "Status", 80)):
            self.rem.heading(c, text=t)
            self.rem.column(c, width=w, stretch=(c == "text"))
        self.rem.pack(fill="both", expand=True, pady=6)
        self._empty_state("reminders", self.rem, "No reminders.\nAdd one above, or ask Claude to remind you.")

    def fill_reminders(self):
        self.rem.delete(*self.rem.get_children())
        items = sorted(reminders.load(), key=lambda r: (bool(r.get("done")), r.get("due") or ""))
        for r in items:
            self.rem.insert("", "end", iid=r["id"], tags=("done",) if r.get("done") else (), values=(
                r["text"], r.get("due") or "next session", "" if r.get("scope") == GLOBAL else r.get("scope"),
                r.get("shown", 0), "done" if r.get("done") else "open"))
        self._show_empty("reminders", not items)

    def add_reminder(self):
        text = self.rem_text.get().strip()
        if not text:
            return
        if not reminders.add(text, self.rem_when.get(), blocked=self._mem.blocked_by if self._mem else None):
            messagebox.showinfo("Reminder", "Not saved: it's on your never-save list.")
        self.rem_text.set("")
        self.fill_reminders()

    def done_reminder(self):
        for rid in self.rem.selection():
            reminders.complete(rid)
        self.fill_reminders()

    def delete_reminder(self):
        sel = self.rem.selection()
        if sel and messagebox.askyesno("Delete reminder", "Delete the selected reminder?"):
            for rid in sel:
                reminders.delete(rid)
            self.fill_reminders()

    # ------------------------------------------------------------ goals tab
    def _build_goals(self, nb):
        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="  Goals  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="New goal").pack(side="left")
        self.goal_text = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.goal_text, width=50)
        e.pack(side="left", padx=6)
        e.bind("<Return>", lambda ev: self.add_goal())
        ttk.Button(top, text="Add", command=self.add_goal, style="Accent.TButton").pack(side="left")
        self.goal_all = tk.BooleanVar()
        ttk.Checkbutton(top, text="Show finished", variable=self.goal_all,
                        command=self.fill_goals).pack(side="right")
        pane = ttk.PanedWindow(f, orient="horizontal")
        pane.pack(fill="both", expand=True, pady=6)
        self.goal_tree = ttk.Treeview(pane, columns=("text", "status", "project", "latest"), show="headings")
        for c, t, w in (("text", "Goal", 380), ("status", "Status", 70), ("project", "Project", 100),
                        ("latest", "Last progress", 100)):
            self.goal_tree.heading(c, text=t)
            self.goal_tree.column(c, width=w, stretch=(c == "text"))
        self.goal_tree.bind("<<TreeviewSelect>>", lambda e: self._show_goal())
        self._empty_state("goals", self.goal_tree, "No goals yet.\nAdd one above, or tell Claude what you're working towards.")
        pane.add(self.goal_tree, weight=3)
        side = ttk.Frame(pane, padding=(8, 0))
        self.goal_log = tk.Text(side, wrap="word", height=10, font=("Segoe UI", 9), state="disabled")
        self.goal_log.pack(fill="both", expand=True)
        row = ttk.Frame(side)
        row.pack(fill="x", pady=4)
        self.goal_note = tk.StringVar()
        ne = ttk.Entry(row, textvariable=self.goal_note)
        ne.pack(side="left", fill="x", expand=True)
        ne.bind("<Return>", lambda ev: self.goal_progress())
        ttk.Button(row, text="Add progress", command=self.goal_progress).pack(side="left", padx=4)
        row2 = ttk.Frame(side)
        row2.pack(fill="x")
        ttk.Button(row2, text="✓ Done", command=lambda: self.goal_status("done")).pack(side="left")
        ttk.Button(row2, text="Drop", command=lambda: self.goal_status("dropped")).pack(side="left", padx=4)
        ttk.Button(row2, text="Reopen", command=lambda: self.goal_status("active")).pack(side="left")
        ttk.Button(row2, text="Delete", command=self.delete_goal).pack(side="right")
        pane.add(side, weight=2)

    def fill_goals(self):
        sel = self.goal_tree.selection()
        self.goal_tree.delete(*self.goal_tree.get_children())
        items = goals.load() if self.goal_all.get() else goals.active()
        for g in sorted(items, key=lambda g: (g["status"] != "active", g.get("created", ""))):
            last = g["updates"][-1]["date"] if g.get("updates") else g.get("created", "")
            self.goal_tree.insert("", "end", iid=g["id"], tags=() if g["status"] == "active" else ("finished",),
                                  values=(g["text"], g["status"], "" if g.get("scope") == GLOBAL else g.get("scope"),
                                          last))
        self._show_empty("goals", not items)
        if sel and self.goal_tree.exists(sel[0]):
            self.goal_tree.selection_set(sel[0])

    def _show_goal(self):
        sel = self.goal_tree.selection()
        g = goals.get(sel[0]) if sel else None
        self.goal_log.config(state="normal")
        self.goal_log.delete("1.0", "end")
        if g:
            lines = [g["text"], f"Started {g.get('created', '?')} · {g['status']}", ""]
            lines += [f"{u['date']}  {u['note']}" for u in reversed(g.get("updates") or [])] or ["No progress notes yet."]
            self.goal_log.insert("1.0", "\n".join(lines))
        self.goal_log.config(state="disabled")

    def add_goal(self):
        text = self.goal_text.get().strip()
        if text:
            if not goals.add(text, blocked=self._mem.blocked_by if self._mem else None):
                messagebox.showinfo("Goal", "Not saved: it's on your never-save list.")
            self.goal_text.set("")
            self.fill_goals()

    def goal_progress(self):
        sel = self.goal_tree.selection()
        if sel and self.goal_note.get().strip():
            goals.update(sel[0], self.goal_note.get())
            self.goal_note.set("")
            self.fill_goals()
            self._show_goal()

    def goal_status(self, status):
        for gid in self.goal_tree.selection():
            goals.update(gid, status=status)
        self.fill_goals()
        self._show_goal()

    def delete_goal(self):
        sel = self.goal_tree.selection()
        if sel and messagebox.askyesno("Delete goal", "Delete this goal and its progress notes?"):
            goals.delete(sel[0])
            self.fill_goals()

    # ------------------------------------------------------------ timeline tab
    def _build_timeline(self, nb):
        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="  Timeline  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Show").pack(side="left")
        self.tl_type = tk.StringVar(value="Everything")
        box = ttk.Combobox(top, textvariable=self.tl_type, state="readonly", width=20,
                           values=["Everything"] + list(timeline.TYPES.values()))
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", lambda e: self.fill_timeline())
        self.tl_days = tk.StringVar(value="90 days")
        d = ttk.Combobox(top, textvariable=self.tl_days, state="readonly", width=10,
                         values=("7 days", "30 days", "90 days", "365 days"))
        d.pack(side="left")
        d.bind("<<ComboboxSelected>>", lambda e: self.fill_timeline())
        ttk.Label(top, style="Muted.TLabel", text="   Bars: new memories per day (last 30 days)").pack(side="left")
        self.tl_chart = tk.Canvas(f, height=90, highlightthickness=0)
        self.tl_chart.pack(fill="x", pady=6)
        self.tl_chart.bind("<Configure>", lambda e: self._draw_chart())
        self.tl = ttk.Treeview(f, columns=("time", "what", "text"), show="tree headings")
        self.tl.heading("#0", text="Day")
        self.tl.column("#0", width=150, stretch=False)
        for c, t, w in (("time", "Time", 60), ("what", "What", 140), ("text", "", 700)):
            self.tl.heading(c, text=t)
            self.tl.column(c, width=w, stretch=(c == "text"))
        self.tl.tag_configure("day", font=("Segoe UI", 9, "bold"))
        self.tl.pack(fill="both", expand=True)
        self._empty_state("timeline", self.tl, "Nothing in this period yet.")
        self._tl_events = []

    def fill_timeline(self):
        days = int(self.tl_days.get().split()[0])
        self._tl_events = timeline.events(max(days, 30))
        want = next((k for k, v in timeline.TYPES.items() if v == self.tl_type.get()), None)
        since = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
        self.tl.delete(*self.tl.get_children())
        current, opened = None, 0
        for e in self._tl_events:
            if (want and e["type"] != want) or e["date"] < since:
                continue
            if e["date"] != current:
                current = e["date"]
                label = time.strftime("%a %d %b %Y", time.strptime(current, "%Y-%m-%d"))
                self.tl.insert("", "end", iid="d" + current, text=label, open=opened < 7, tags=("day",))
                opened += 1
            self.tl.insert("d" + current, "end", text="", tags=(e["type"],),
                           values=(e["time"], timeline.TYPES[e["type"]], e["text"]))
        self._show_empty("timeline", not self.tl.get_children())
        self._draw_chart()

    def _draw_chart(self):
        c = self.tl_chart
        c.delete("all")
        data = timeline.per_day(self._tl_events, 30)
        w, h = max(c.winfo_width(), 300), int(c["height"])
        top = max([n for _, n in data] + [1])
        bw = w / len(data)
        for i, (d, n) in enumerate(data):
            bh = (h - 22) * n / top
            x = i * bw
            c.create_rectangle(x + 2, h - 16 - bh, x + bw - 2, h - 16, fill=self.pal["bar_peak"] if n and n == top else
                               self.pal["bar"] if n else self.pal["bar_empty"],
                               outline="")
            if n:
                c.create_text(x + bw / 2, h - 20 - bh, text=str(n), font=("Segoe UI", 7), anchor="s",
                              fill=self.pal["text"])
            if i % 5 == 0 or i == len(data) - 1:
                c.create_text(x + bw / 2, h - 2, text=d[5:], font=("Segoe UI", 7), anchor="s", fill=self.pal["muted"])

    # ------------------------------------------------------------ insights tab
    def _build_insights(self, nb):
        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="  Insights  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, style="Muted.TLabel", text="Each night memory \"dreams\": it looks across your memories, "
                                               "sessions and goals for patterns. Insights stay unsure until you "
                                               "confirm them.").pack(side="left")
        ttk.Button(top, text="Dream now", command=self.dream_now).pack(side="right")
        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=4)
        ttk.Button(btns, text="✓ That's right", command=lambda: self.insight_answer(True)).pack(side="left")
        ttk.Button(btns, text="✗ Not true", command=lambda: self.insight_answer(False)).pack(side="left", padx=6)
        self.ins = ttk.Treeview(f, columns=("text", "evidence", "status"), show="tree headings")
        self.ins.heading("#0", text="Night")
        self.ins.column("#0", width=140, stretch=False)
        for c, t, w in (("text", "Insight", 520), ("evidence", "Because", 260), ("status", "Status", 90)):
            self.ins.heading(c, text=t)
            self.ins.column(c, width=w, stretch=(c == "text"))
        self.ins.pack(fill="both", expand=True)
        self._empty_state("insights", self.ins, "No dreams yet.\nThey start after the first daily cleanup.")

    def fill_insights(self):
        self.ins.delete(*self.ins.get_children())
        mem = self._mem
        for i, run in enumerate(reversed(dream.runs())):
            node = self.ins.insert("", "end", text=run.get("date", ""), open=i < 5,
                                   values=("" if run.get("insights") else "(nothing new)", "", ""))
            for ins in run.get("insights") or []:
                m = mem.get(ins.get("id")) if mem else None
                status = "gone" if not m else ("open" if m.review else "confirmed")
                self.ins.insert(node, "end", iid="i" + ins["id"] + str(i), tags=(status,), text="",
                                values=(ins["text"], ins.get("evidence", ""),
                                        {"open": "unsure", "confirmed": "confirmed", "gone": "dismissed"}[status]))
        self._show_empty("insights", not self.ins.get_children())

    def insight_answer(self, yes: bool):
        sel = self.ins.selection()
        if not sel or not sel[0].startswith("i"):
            return
        mid = sel[0][1:9]
        if yes:
            self._write(lambda mem: mem.confirm(mid, by_user=True))
        else:
            self._write(lambda mem: mem.deny(mid, force=True))
        self.fill_insights()

    def dream_now(self):
        try:
            import ai
            ai.spawn("dream")
            self.status.config(text="Dreaming in the background… new insights appear here in a minute.")
            self.after(60000, self.fill_insights)
        except Exception as e:
            messagebox.showerror("Dream", str(e))

    # ------------------------------------------------------------ never-save tab
    def _build_never(self, nb):
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="  Never save  ")
        ttk.Label(f, text="Things Claude must never remember", style="Big.TLabel").pack(anchor="w")
        ttk.Label(f, style="Muted.TLabel", wraplength=900, justify="left", text=(
            "Add a topic, word or phrase (for example: health, my sister, passwords, money). Anything "
            "matching it is not saved, not kept in the chat log, and not sent to the background "
            "fact picker. With meaning search on, closely related wording is caught too.")).pack(anchor="w", pady=(2, 8))
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.rule_text = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.rule_text, width=50)
        e.pack(side="left")
        e.bind("<Return>", lambda ev: self.add_rule())
        ttk.Button(row, text="Add rule", command=self.add_rule, style="Accent.TButton").pack(side="left", padx=6)
        ttk.Button(row, text="Remove selected", command=self.remove_rule).pack(side="left")
        ttk.Button(row, text="Show matching memories", command=self.show_rule_matches).pack(side="left", padx=6)
        self.rules = ttk.Treeview(f, columns=("text", "since", "matches"), show="headings", height=12)
        for c, t, w in (("text", "Never save", 500), ("since", "Since", 110), ("matches", "Saved memories matching", 180)):
            self.rules.heading(c, text=t)
            self.rules.column(c, width=w, stretch=(c == "text"))
        self.rules.pack(fill="both", expand=True, pady=8)
        self._empty_state("never-save", self.rules, "No never-save rules.\nAdd a topic above to keep it out of memory.")

    def fill_rules(self):
        self.rules.delete(*self.rules.get_children())
        mem = self._mem
        for r in store.never_rules():
            n = len([m for m in mem.matching(r["text"]) if m.tier != SHORT]) if mem else 0
            self.rules.insert("", "end", iid=r["id"], values=(r["text"], r.get("created", ""), n or ""))
        self._show_empty("never-save", not self.rules.get_children())

    def add_rule(self):
        text = self.rule_text.get().strip()
        if not text:
            return
        r = store.add_never_rule(text)
        self.rule_text.set("")
        hits = self._write(lambda mem: [(m.id, m.text, m.tier) for m in mem.matching(r["text"])]) or []
        shorts = [h for h in hits if h[2] == SHORT]
        saved = [h for h in hits if h[2] != SHORT]
        if shorts:
            ids = {h[0] for h in shorts}
            self._write(lambda mem: setattr(mem, "items", [m for m in mem.items if m.id not in ids]))
        eps = [e for e in episodes.load() if self._mem and self._mem.blocked_by(e["summary"])]
        if saved or eps:
            listing = "\n".join(f"• {t}" for _, t, _ in saved[:15]) + ("\n…" if len(saved) > 15 else "")
            parts = []
            if saved:
                parts.append(f"{len(saved)} saved memories match '{r['text']}':\n\n{listing}")
            if eps:
                parts.append(f"{len(eps)} session summaries mention it.")
            if messagebox.askyesno("Delete matching memories?", "\n\n".join(parts) +
                                   "\n\nDelete them now? (No keeps them; new ones won't be saved either way.)"):
                ids = {h[0] for h in saved}
                if ids:
                    self._write(lambda mem: [mem.deny(i, force=True) for i in ids])
                if eps and self._mem is not None:
                    episodes.forget_matching(self._mem.blocked_by)
        self.fill_rules()
        self.fill()

    def remove_rule(self):
        for rid in self.rules.selection():
            store.remove_never_rule(rid)
        self.reload(force=True)
        self.fill_rules()

    def show_rule_matches(self):
        sel = self.rules.selection()
        if not sel or not self._mem:
            return
        text = self.rules.item(sel[0], "values")[0]
        hits = [m for m in self._mem.matching(text) if m.tier != SHORT]
        if not hits:
            messagebox.showinfo("Never save", f"No saved memories match '{text}'.")
            return
        self.q.set(text)
        self.filter.set("All")
        self.proj.set("All projects")
        self.nb.select(0)
        self.fill()

    # ------------------------------------------------------------ activity tab
    def _build_activity(self, nb):
        f = ttk.Frame(nb, padding=6)
        nb.add(f, text="  Activity  ")
        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="Recent memory activity (newest first)").pack(side="left")
        ttk.Button(top, text="Refresh", command=self.fill_activity).pack(side="right")
        self.log = tk.Text(f, wrap="word", font=("Consolas", 9), state="disabled")
        sb = ttk.Scrollbar(f, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.pack(side="left", fill="both", expand=True, pady=6)
        self._empty_state("activity", self.log, "Nothing has happened yet.")
        sb.pack(side="right", fill="y", pady=6)

    def fill_activity(self):
        p = store.data_dir() / "activity.log"
        lines = []
        try:
            raw = p.read_text(encoding="utf-8").splitlines()[-400:]
        except FileNotFoundError:
            raw = []
        for ln in reversed(raw):
            try:
                d = json.loads(ln)
            except Exception:
                continue
            t, ev = d.pop("t", ""), d.pop("event", "")
            detail = []
            for k, v in d.items():
                if v in (None, "", [], {}):
                    continue
                if isinstance(v, (list, dict)):
                    v = json.dumps(v, ensure_ascii=False)
                detail.append(f"{k}: {v}")
            lines.append(f"{t}  {ev}\n    " + "\n    ".join(detail) if detail else f"{t}  {ev}")
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.insert("1.0", "\n".join(lines))
        self._show_empty("activity", not lines)
        self.log.config(state="disabled")

    # ------------------------------------------------------------ settings tab
    def _build_settings(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="  Settings  ")
        cfg = store.config()
        self.s_ai = tk.BooleanVar(value=bool(cfg.get("ai_extract", True)))
        self.s_every = tk.IntVar(value=int(cfg.get("extract_every", 6)))
        self.s_hours = tk.IntVar(value=int(cfg.get("cleanup_hours", 20)))
        self.s_sem = tk.DoubleVar(value=float(cfg.get("never_save_meaning", 0.5)))
        self.s_paused = tk.BooleanVar(value=bool(cfg.get("paused", False)))
        self.s_mood = tk.BooleanVar(value=bool(cfg.get("mood_tracking", True)))
        self.s_dream = tk.BooleanVar(value=bool(cfg.get("dreaming", True)))
        mrow = ttk.Frame(f)
        mrow.grid(row=8, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Checkbutton(mrow, text="Notice mood and energy patterns (they stay unsure until you confirm them)",
                        variable=self.s_mood, command=self.save_settings).pack(side="left")
        ttk.Button(mrow, text="Forget mood data", command=self.forget_moods).pack(side="left", padx=8)
        ttk.Checkbutton(f, text="Dream at night: look for patterns and insights (unsure until you confirm)",
                        variable=self.s_dream, command=self.save_settings).grid(row=9, column=0, columnspan=2,
                                                                                 sticky="w", pady=3)
        ttk.Checkbutton(f, text="Pause memory: save nothing from any chat (forget mode everywhere)",
                        variable=self.s_paused, command=self.save_settings).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(6, 3))
        ttk.Checkbutton(f, text="Let a background Claude (Haiku) pick facts from chats",
                        variable=self.s_ai).grid(row=0, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(f, text="Pick facts after this many messages").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Spinbox(f, from_=1, to=50, textvariable=self.s_every, width=6).grid(row=1, column=1, sticky="w")
        ttk.Label(f, text="Clean up at most every (hours)").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Spinbox(f, from_=1, to=168, textvariable=self.s_hours, width=6).grid(row=2, column=1, sticky="w")
        ttk.Label(f, text="Never-save meaning match (0 = exact words only, lower = stricter)").grid(
            row=3, column=0, sticky="w", pady=3)
        ttk.Spinbox(f, from_=0, to=0.95, increment=0.05, textvariable=self.s_sem, width=6).grid(
            row=3, column=1, sticky="w")
        b = ttk.Frame(f)
        b.grid(row=4, column=0, columnspan=2, sticky="w", pady=12)
        ttk.Button(b, text="Save settings", command=self.save_settings, style="Accent.TButton").pack(side="left")
        ttk.Button(b, text="Clean up now", command=self.cleanup_now).pack(side="left", padx=6)
        ttk.Button(b, text="Open data folder", command=self.open_folder).pack(side="left")
        b2 = ttk.Frame(f)
        b2.grid(row=6, column=0, columnspan=2, sticky="w", pady=(0, 12))
        ttk.Button(b2, text="Export everything…", command=self.export_all).pack(side="left")
        ttk.Button(b2, text="Import…", command=self.import_file).pack(side="left", padx=6)
        ttk.Button(b2, text="Back up now", command=self.backup_now).pack(side="left")
        ttk.Button(b2, text="Voice inbox folder", command=self.open_voice_inbox).pack(side="left", padx=6)
        ttk.Label(b2, style="Muted.TLabel", text="  A backup is also made automatically every day "
                                              "(newest 14 kept in the backups folder).").pack(side="left")
        ttk.Label(f, style="Muted.TLabel", wraplength=800, justify="left", text=(
            f"Memory app {VERSION}. Your memories stay on this computer in {store.data_dir()}. "
            "They are never part of the plugin's code or its GitHub repository.")).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=8)

    def export_all(self):
        p = filedialog.asksaveasfilename(title="Export memory", defaultextension=".json",
                                         initialfile=f"memory-export-{time.strftime('%Y-%m-%d')}.json",
                                         filetypes=[("JSON", "*.json")])
        if p:
            backup.export(p)
            self.status.config(text=f"Exported to {p}")

    def import_file(self):
        p = filedialog.askopenfilename(title="Import memory", filetypes=[("JSON", "*.json"), ("All", "*.*")])
        if not p:
            return
        try:
            data = backup.read_export(p)
        except Exception as e:
            messagebox.showerror("Import", f"Couldn't read that file: {e}")
            return
        n = len(data.get("memories") or [])
        ans = messagebox.askyesnocancel(
            "Import", f"The file has {n} memories, {len(data.get('never_save') or [])} never-save rules and "
                      f"{len(data.get('episodes') or [])} session summaries.\n\nYes = add them to your memory "
                      "(duplicates and never-save matches are skipped).\nNo = REPLACE your memories with the file.\n"
                      "A backup is taken first either way.")
        if ans is None:
            return
        if ans is False and not messagebox.askyesno("Replace memory", "Really replace all your memories with "
                                                                      "this file? (A backup is taken first.)"):
            return
        r = backup.import_data(data, replace=(ans is False))
        self.reload(force=True)
        messagebox.showinfo("Import", f"Added {r['memories']} memories, {r['rules']} rules and {r['episodes']} "
                                      f"sessions. Skipped {r['skipped_same']} already known and "
                                      f"{r['skipped_private']} on your never-save list.")

    def open_voice_inbox(self):
        import voice
        d = str(voice.inbox())
        if os.name == "nt":
            os.startfile(d)  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", d])
        self.status.config(text="Drop audio files in this folder; they're transcribed locally at the next session start.")

    def backup_now(self):
        p = backup.snapshot("manual")
        self.status.config(text=f"Backed up to {p}" if p else "Nothing to back up yet.")

    def forget_moods(self):
        n = len(mood.load())
        pats = [m for m in (self._mem.items if self._mem else []) if m.kind == "mood"]
        if not messagebox.askyesno("Forget mood data", f"Delete {n} mood notes and {len(pats)} mood patterns?"):
            return
        mood.forget_all()
        ids = {m.id for m in pats}
        self._write(lambda mem: [mem.deny(i, force=True) for i in ids])
        self.status.config(text="Mood data deleted.")

    def save_settings(self):
        p = store.data_dir() / "config.json"
        cfg = store.config()
        try:
            cfg.update(ai_extract=self.s_ai.get(), paused=self.s_paused.get(), mood_tracking=self.s_mood.get(), dreaming=self.s_dream.get(), extract_every=max(1, int(self.s_every.get())),
                       cleanup_hours=max(1, int(self.s_hours.get())),
                       never_save_meaning=max(0.0, min(0.95, float(self.s_sem.get()))))
        except (tk.TclError, ValueError):
            messagebox.showerror("Settings", "Please enter numbers.")
            return
        p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        self.status.config(text="Settings saved.")

    def cleanup_now(self):
        try:
            import ai
            ai.spawn("cleanup")
            self.status.config(text="Cleanup started in the background. The list updates when it's done.")
        except Exception as e:
            messagebox.showerror("Cleanup", str(e))

    def open_folder(self):
        d = str(store.data_dir())
        if os.name == "nt":
            os.startfile(d)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", d])
        else:
            subprocess.Popen(["xdg-open", d])

    # ------------------------------------------------------------ refresh
    def _current_tab(self) -> str:
        return self.nb.tab(self.nb.select(), "text").strip()

    def _tab_changed(self):
        self._update_tab_art()
        fill = {"Sessions": self.fill_sessions, "Reminders": self.fill_reminders, "Goals": self.fill_goals, "Timeline": self.fill_timeline, "Insights": self.fill_insights,
                "Never save": self.fill_rules, "Activity": self.fill_activity}.get(self._current_tab())
        if fill:
            fill()

    def _tick(self):
        try:
            if not self.dirty:
                before = self._file_sig
                self.reload()
                if self._file_sig != before and self._current_tab() == "Never save":
                    self.fill_rules()
        finally:
            self.after(REFRESH_MS, self._tick)


def main():
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    App().mainloop()


if __name__ == "__main__":
    main()
