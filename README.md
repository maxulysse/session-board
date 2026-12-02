<img src="https://raw.githubusercontent.com/maxulysse/session-board/main/logo.svg" width="96" alt="">

# session-board

Local browser view of Claude Code, opencode, Copilot CLI and Mistral Vibe sessions on this machine: who is waiting on you, what is working, and what ran recently.

![Map view: projects with their running sessions; amber ones wait on you](https://raw.githubusercontent.com/maxulysse/session-board/main/docs/map.png)

## Install

Linux or macOS, Python 3.10 or newer. No dependencies to install: the map's d3-force ships with the package (see [Bundled code](#bundled-code)).

Try it without installing, with [uv](https://docs.astral.sh/uv/):

```sh
uvx session-board
```

`uvx` reuses the copy it downloaded first; `uvx session-board@latest` gets the newest release.

Install the `session-board` command, with uv or [pipx](https://pipx.pypa.io/):

```sh
uv tool install session-board
pipx install session-board
```

Update with `uv tool upgrade session-board` or `pipx upgrade session-board`; uninstall with `uv tool uninstall session-board` or `pipx uninstall session-board`.

Unreleased changes: `uvx --from git+https://github.com/maxulysse/session-board session-board`, or from a clone, no install needed:

```sh
git clone https://github.com/maxulysse/session-board
cd session-board
python3 -m session_board
```

## Usage

```sh
session-board                                 # opens the board in your browser; Ctrl-C to stop
session-board --no-open --port 8765 --days 7
```

- `--port N`: port to listen on; default, a free one
- `--days N`: how far back History goes; default 14
- `--no-open`: print the URL instead of opening a browser

On a remote machine, run `session-board --no-open --port 8765` there and `ssh -L 8765:127.0.0.1:8765 <host>` locally, then open the printed URL.

## What it reads

It reads, never writes:

- running Claude Code sessions: `<config>/sessions/*.json` (`pid`, `procStart`, `startedAt`, `status`, `cwd`)
- recent Claude Code transcripts: `<config>/projects/*/*.jsonl` (`ai-title` records, first prompt, `cwd`) and `<config>/projects/*/*/subagents/*.meta.json`
- opencode sessions: `$XDG_DATA_HOME/opencode/opencode.db` (default `~/.local/share`), read-only; the newest session in the folder of a running `opencode` process is live, and works from `time_busy` until `time_idle`
- Copilot CLI sessions: `~/.copilot/session-store.db`, read-only; a session runs while Copilot holds `session-state/<id>/inuse.<pid>.lock`, and its `events.jsonl` tells working from waiting
- Mistral Vibe sessions: `~/.vibe/logs/session/` (`.session_index.json`, `unified/<id>/meta.json`); a session runs while `active/<id>.lock.json` names a live process, and its `journal/*.jsonl` tells working from waiting

`<config>` is every `~/.claude*` folder and `$CLAUDE_CONFIG_DIR`.
These are each tool's internal files, last checked with Claude Code 2.1.334 and Mistral Vibe 3.0.3; a missing field shows less on the board but never stops it.
On macOS, opencode sessions show in History only, and a crashed session whose PID a new process reuses can show as running: both need Linux's `/proc`.

The server listens on `127.0.0.1` only. Every request needs the random key in the printed URL, except the bundled d3-force script.

## The board

The page refreshes every 5 s while its tab is visible. Pick what to show (**Now** or **History**) and how (**Map** or **Kanban**); the URL hash keeps the choice, e.g. `#history/kanban`.

- **Now**: running sessions. Sessions not working (for Claude Code: not `busy` and not running a shell command) are waiting on you (amber, pulsing). Subagents show as small dots, blue while they run.
- **History**: sessions of the last `--days` that are no longer running, fading with age.
- **Map**: one graph of everything: projects (the outermost git work tree around the session's folder, so a checkout nested inside a repo joins it) on a ring, their sessions fanned out behind them. The side table lists projects: click a column to sort, again to reverse; click a project for its details. Each session shows its tool (claude, opencode, copilot or vibe).
- **Kanban**: one card per session, with its tool. Now has columns waiting on you and working; History has today, yesterday, this week and older.

![Kanban view: sessions waiting on you and working](https://raw.githubusercontent.com/maxulysse/session-board/main/docs/kanban.png)

The tab icon counts the sessions waiting on you (amber), turns green when none wait, and grey on History.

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

## Bundled code

The map moves project names clear of sessions and each other with [d3-force](https://d3js.org/d3-force), bundled so the board works offline.
`session_board/d3-force.min.js` joins the npm `dist/*.min.js` files of d3-dispatch 3.0.2, d3-timer 3.0.2, d3-quadtree 3.0.2 and d3-force 3.0.1, in that order; their ISC license is in `session_board/d3-force.LICENSE`.
To update, replace those files and the versions here and in `d3-force.LICENSE`.

Tests: `python3 -m unittest`
