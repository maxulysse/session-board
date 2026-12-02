# Changelog

## 0.1.0 (unreleased)

### Added

- Local browser board of running and recent Claude Code and opencode sessions
- **Now** and **History** scopes, each as a **Map** or **Kanban** view
- Sessions grouped by git work tree project
- Claude Code subagents and opencode subsessions shown per session
- Folder aliases in `~/.config/session-board/aliases.json` for renamed folders
- MIT license
- Logo: a two-light board, amber waiting and green working with agents
- Filter box for projects and sessions; sortable project table beside the map
- Ignore list in `~/.config/session-board/ignore.json` for folders and session ids
- Light/dark theme switch; follows the system until used
- `session-board` command, installable with `uvx` or `pipx`
- `$CLAUDE_CONFIG_DIR`, `$XDG_DATA_HOME` and `$XDG_CONFIG_HOME` are honored
- CI tests on Linux and macOS, Python 3.10 and 3.13

### Changed

- Page polls only while its tab is visible
- Legend labels blue dots "agent running"
- Legend shows only what the current scope draws
- Kanban columns wrap on narrow screens
- Checkouts nested in a repo, like Delta's, join that repo's project
- Simplify session data sent to the page; board is unchanged
- Code moves into the `session_board` package; run it with `python3 -m session_board`
- Exits with a message on Windows, which is not supported

### Fixed

- Board stays up on opencode database, transcript and alias errors
- Running subagents show blue; subagents of ended sessions never do
- Sessions running a shell command show as working, not waiting
- Reused PIDs no longer show as live sessions
- Title cache forgets deleted transcripts and those older than `--days`
- Non-string alias values are skipped instead of stopping the board
- The most specific folder alias wins
- Project table leaves "Last used" blank for sessions without a time
- Unreadable transcripts are skipped instead of stopping the board
- Agents of a resumed session's dead run no longer show as running
- Simplify `pid_alive` fallback; behavior is unchanged
