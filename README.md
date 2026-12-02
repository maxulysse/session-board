<img src="logo.svg" width="96" alt="">

# session-board

Local browser view of Claude Code and opencode sessions on this machine: who is waiting on you, what is working, and what ran recently.

Linux and macOS, Python 3.10+, no dependencies.

![Map view: projects with their running sessions; amber ones wait on you](docs/map.png)

```sh
uvx --from git+https://github.com/maxulysse/session-board session-board   # or: pipx install git+https://github.com/maxulysse/session-board
session-board                          # opens a browser tab; Ctrl-C to stop
session-board --no-open --port 8765 --days 7
```

From a clone: `python3 -m session_board`.

## What it reads

It reads, never writes:

- running Claude Code sessions: `<config>/sessions/*.json` (`pid`, `procStart`, `startedAt`, `status`, `cwd`)
- recent Claude Code transcripts: `<config>/projects/*/*.jsonl` (`ai-title` records, first prompt, `cwd`) and `<config>/projects/*/*/subagents/*.meta.json`
- opencode sessions: `$XDG_DATA_HOME/opencode/opencode.db` (default `~/.local/share`), read-only

`<config>` is every `~/.claude*` folder and `$CLAUDE_CONFIG_DIR`.
These are Claude Code's internal files, last checked with Claude Code 2.1.334; a missing field shows less on the board but never stops it.
On macOS, a crashed session whose PID a new process reuses can show as running: the PID-reuse check needs Linux's `/proc`.

The server listens on `127.0.0.1` only. Every request needs the random key in the printed URL.

## The board

The page refreshes every 5 s while its tab is visible. Pick what to show (**Now** or **History**) and how (**Map** or **Kanban**); the URL hash keeps the choice, e.g. `#history/kanban`.

- **Now**: running sessions. Sessions that are not `busy` or running a shell command are waiting on you (amber, pulsing). Subagents show as small dots, blue while they run.
- **History**: sessions of the last `--days` that are no longer running, fading with age.
- **Map**: one graph of everything: projects (the outermost git work tree around the session's folder, so checkouts nested in a repo, like Delta's, join that repo) on a ring, their sessions fanned out behind them. The side table lists projects: click a column to sort, again to reverse; click a project for its details.
- **Kanban**: one card per session. Now has columns waiting on you and working; History has today, yesterday, this week and older.

![Kanban view: sessions waiting on you and working](docs/kanban.png)

The tab's icon shows how many sessions wait on you (amber), or none (green); grey on History.

The filter box keeps sessions whose title, project or folder contains its text. The sun/moon switch picks a light or dark theme; until you use it, the page follows the system.

## Configuration

Both files live in `$XDG_CONFIG_HOME/session-board/` (default `~/.config/session-board/`), are optional, and are read on every refresh.

Renamed a folder? Map the old path to the new one in `aliases.json`, and its old sessions join the new project:

```json
{ "~/workspace/old-name": "~/workspace/new-name" }
```

Hide sessions in `ignore.json`: folder patterns, matched after aliases (a folder includes its subfolders), and session ids, shown in each session's tooltip:

```json
{ "folders": ["~/workspace/tmp-*"], "sessions": ["<session id>"] }
```

Tests: `python3 -m unittest`
