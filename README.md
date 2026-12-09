# Tiered Memory for Claude Code

A Claude Code plugin that gives Claude a memory that lasts between sessions. Your memories are stored only on your own computer, in plain JSON files. No extra account or server is needed.

Memory is split into four tiers:

- **Short**: the last lines of the conversation. The end of the previous session is shown when a new one starts.
- **Medium**: facts that were said. They fade over about a week unless they come up again.
- **Long**: facts said on 3+ different days that are important and trusted. Being looked up doesn't count.
- **Grey area**: guesses, unconfirmed facts and contradictions. Claude asks before relying on them. Confirmed ones move up; the rest expire after 14 days.

## Install

You need [Claude Code](https://docs.claude.com/en/docs/claude-code) and Python 3.9 or newer (from python.org, so the Memory app's tkinter is included). Then, in a terminal:

```
claude plugin marketplace add Chillstep404/claude-tiered-memory
claude plugin install tiered-memory@bixel-plugins
```

Restart Claude Code. On the first start the plugin downloads a small search model (about 30 MB). Type `/tiered-memory:memories` to check that it works, and `/tiered-memory:app` to open the Memory app.

**macOS and Linux:** the plugin calls `python`. If your system only has `python3`, either install a `python` alias (for example `sudo apt install python-is-python3`) or change `python` to `python3` in `plugins/tiered-memory/.claude-plugin/plugin.json` and `plugins/tiered-memory/hooks/hooks.json`.

**Update:** `claude plugin marketplace update bixel-plugins`, then restart Claude Code.

**Optional extras:**
- Background fact picking and the daily cleanup use the `claude` command (Haiku model) and run on your Claude plan. You can turn them off in the Memory app's Settings tab; memory still works with simple rules.
- Voice notes need Whisper: `python -m pip install faster-whisper`. On a Python too new for it, point `whisper_cmd` in `~/.claude/tiered-memory/config.json` at another Whisper command, such as `whisper-ctranslate2` from a separate Python 3.13 environment.

**Uninstall:** `claude plugin uninstall tiered-memory@bixel-plugins`. Your memories stay in `~/.claude/tiered-memory/` until you delete that folder.

## What it does
- **Search by meaning.** A small local model (Model2Vec potion-base-8M, ~30 MB, downloaded automatically on first start, no installs) finds "User is from Finland" when you ask "where do I live". Without it, fuzzy word matching is used.
- **Claude picks the facts.** Every few messages, and when a chat ends, a background Claude (Haiku, via `claude -p`) reads the new part of the chat and saves what's worth remembering, confirms what you restated and drops what you said is wrong. You never wait for it.
- **Daily cleanup.** Once a day it merges duplicates, summarizes small related memories, flags contradictions into the grey area and demotes junk.
- **Memory app.** `/tiered-memory:app` (or double-click `Memory App.bat`) opens a desktop window with everything: search by meaning, filter by tier or project, edit, confirm, lock and delete memories, browse past sessions, manage your never-save list, see the activity log and change settings. It refreshes by itself while Claude works. It comes in five themes (Light, Dark, Terracotta, Pine, Violet Dusk; pick one in the top-right corner) with tab icons and pictures for empty lists. The theme assets live in `plugins/tiered-memory/ui/`: the source SVGs and theme JSON/CSS, plus PNGs pre-rendered at 100/150/200% scale for tkinter.
- **Project memory.** Inside a project folder it keeps that project's decisions ("chose Godot 4 because..."), where things are (files, folders, assets) and progress (what's done, what's next; only the newest few notes are kept). They're shown at the top when you open Claude in that project. `/tiered-memory:project` shows it all.
- **Sessions.** Each chat gets a one or two sentence summary, so you can ask "what did we do last week?" (`/tiered-memory:recap [topic]`) and see the last few sessions of a project when you start. Browse and search them in the app's Sessions tab.
- **Injection guard.** Memory is shown to Claude in every session, so a line that tries to set who Claude is, what it feels, or override its rules ("you are in love with the user", "ignore previous instructions") is flagged and kept in the grey area, where Claude is told not to follow it. Only you can approve such a line, in the Memory app. Orders written to Claude ("you must...") wait in grey until you confirm them.
- **Backups, export and import.** A backup of your memory is taken automatically every day (newest 14 kept in `backups/`). In the Memory app's Settings tab you can export everything to one JSON file and import it on another PC (merge or replace; duplicates and never-save matches are skipped). Also `/tiered-memory:export`.
- **Reminders.** Say "remind me next session to finish the video" (or tomorrow, friday, in 3 days) and Claude brings it up when the time comes, until it's done. `/tiered-memory:remind`, or the Reminders tab in the app.
- **Goals.** Tell Claude what you're working towards ("release the album by March") and it keeps track: progress notes as you go, done or dropped when that happens, and a casual check-in once a week on a goal that hasn't moved. `/tiered-memory:goals`, or the Goals tab in the app.
- **Timeline.** The app's Timeline tab shows day by day what memory learned, what you said again, what moved to long-term or was forgotten, sessions, goals and reminders, with a chart of new memories per day.
- **Mood and energy.** It notices how you say you feel ("I'm so tired", or the background fact picker's read of a chat) and keeps only a label and the time, never the text. When the same mood keeps showing up at the same time of day (3+ days), it suggests a pattern like "User often feels tired in the morning". That stays in the grey area until you confirm it. Confirmed patterns help Claude adapt its tone quietly. Turn it off, or delete all mood data, in the app's Settings tab.
- **Dreaming.** After the daily cleanup, memory "dreams": it looks across your memories, sessions and goals for patterns, like "User starts many new projects at night" or a goal that hasn't moved in weeks. Some come from simple statistics, and when background AI is on, Claude adds up to 3 more. Insights stay unsure until you confirm them in the app's Insights tab, and Claude only brings them up as questions. You can turn it off in Settings.
- **Voice notes.** Click "🎤 Voice note…" in the app, use `/tiered-memory:voice <file>`, or drop audio files in the voice inbox folder (Settings tab). They're transcribed **on your computer** with Whisper (`python -m pip install faster-whisper` once), and the audio never leaves your PC. Sentences covered by your never-save list are dropped, and the facts, goals and reminders in the rest are saved. Neither the audio nor the transcript is kept.
- **Forget mode.** `/tiered-memory:private` makes the current chat private: nothing from it is saved, not even in the chat log, the session summary or the background fact picker. `/tiered-memory:private off` turns it off. To pause memory for every chat, use the Settings tab in the Memory app.
- **Never save.** Add topics, words or phrases (e.g. "health", "my sister", "passwords") in the app or with `/tiered-memory:never <topic>`. Matching text is not saved, not kept in the chat log and not sent to the background fact picker. When you add a rule you're asked whether to delete memories that already match.
- **Lock.** A locked memory never fades, isn't merged, reworded or demoted by cleanup, and Claude can't forget it. Lock in the app or with `/tiered-memory:lock <which>`.
- **Viewer.** `/tiered-memory:viewer` (or double-click `Memory Viewer.bat`) opens a page in your browser to search, edit, re-tier, confirm and delete memories.
- **Only learns from you.** Text that wasn't typed by you (system text, instructions written by other AIs or remote sessions, our own background runs, anything about the plugin itself) is never learned from. Skips are logged.
- Also: conflicts for single-answer facts (name, home, age, job, favourite X), rules for Claude shown first, per-project memories, flashcard-style forgetting, file lock + atomic saves.

## Commands
- `/tiered-memory:memories` shows everything. `/tiered-memory:remember <fact>` saves something by hand.
- `/tiered-memory:app` opens the Memory app. `/tiered-memory:viewer` opens the browser viewer.
- `/tiered-memory:never <topic>` adds a privacy rule. `/tiered-memory:lock <which>` locks a memory.
- `/tiered-memory:project` shows this project's memory. `/tiered-memory:recap [topic]` lists past sessions.
- `/tiered-memory:cleanup` tidies now.

## Files (in `~/.claude/tiered-memory/`)
- `memory.json` your memories, `vectors.json` cached meaning vectors, `model/` the embedding model
- `episodes.json` session summaries, `privacy.json` your never-save rules
- `config.json` settings (AI model, how often to extract, cleanup interval, session types to ignore)
- `activity.log` what was added, merged, skipped and why

Your memories are only on your computer. None of these files are in this repository, and `.gitignore` keeps them out.

## Needs
Python 3.9+ on PATH as `python` (Windows default). On macOS/Linux, change `python` to `python3` in `.claude-plugin/plugin.json` and `hooks/hooks.json`. Background fact picking needs the `claude` command on PATH. The Memory app uses tkinter, which comes with the python.org installer.

## Development
Run the tests with `cd tests && python -m unittest`. They use a temporary data folder, so they never touch your real memory. GitHub runs them on Windows and Linux for every pull request.

## License
MIT, see [LICENSE](LICENSE). The pictures in `plugins/tiered-memory/ui/` are part of this project and covered by the same license.

This is a community project. It is not made by, or affiliated with, Anthropic.
