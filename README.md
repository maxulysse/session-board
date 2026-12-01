# session-board

Local browser view of Claude Code and opencode sessions on this machine: who is waiting on you, what is working, and what ran recently.

```sh
python3 session_board.py            # opens a browser tab; Ctrl-C to stop
python3 session_board.py --no-open --port 8765 --days 7
```

Python 3.10+, stdlib only. It reads, never writes:

- running Claude Code sessions: `~/.claude*/sessions/*.json` (live PID, `idle` or `busy` status)
- recent Claude Code transcripts: `~/.claude*/projects/*/*.jsonl` (title, folder)
- opencode sessions: `~/.local/share/opencode/opencode.db` (read-only)

The server listens on `127.0.0.1` only. Every request needs the random key in the printed URL.

The page refreshes every 5 s while its tab is visible. Pick what to show (**Now** or **History**) and how (the **Map / Kanban** switch); the URL hash keeps the choice, e.g. `#history/kanban`.

- **Now**: running sessions. Sessions that are not `busy` or running a shell command are waiting on you (amber, pulsing). Subagents show as small dots, blue while they run.
- **History**: sessions of the last `--days` that are no longer running, fading with age.
- **Map**: one graph of everything: projects (the outermost git work tree around the session's folder, so Delta's checkouts join their repo) on a ring, their sessions fanned out behind them. The side table lists projects: click a column to sort, again to reverse; click a project for its details.
- **Kanban**: one card per session. Now has columns waiting on you and working; History has today, yesterday, this week and older.

The filter box keeps sessions whose title, project or folder contains its text. The sun/moon switch picks a light or dark theme; until you use it, the page follows the system.

Renamed a folder? Map the old path to the new one in `~/.config/session-board/aliases.json`, and its old sessions join the new project:

```json
{ "~/workspace/old-name": "~/workspace/new-name" }
```

Hide sessions in `~/.config/session-board/ignore.json`: folder patterns, matched after aliases (a folder includes its subfolders), and session ids, shown in each session's tooltip:

```json
{ "folders": ["~/workspace/tmp-*"], "sessions": ["<session id>"] }
```

Tests: `python3 -m unittest`
