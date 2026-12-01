# Changelog

## v0.1.0 (unreleased)

### Added

- Local browser board of running and recent Claude Code and opencode sessions
- **Now** and **History** scopes, each as a **Map** or **Kanban** view
- Sessions grouped by git work tree project
- Claude Code subagents and opencode subsessions shown per session
- Folder aliases in `~/.config/session-board/aliases.json` for renamed folders
- MIT license

### Changed

- Page polls only while its tab is visible
- Legend labels blue dots "agent running"
- Simplify session data sent to the page; board is unchanged

### Fixed

- Board stays up on opencode database, transcript and alias errors
- Running subagents show blue; subagents of ended sessions never do
- Sessions running a shell command show as working, not waiting
- Reused PIDs no longer show as live sessions
- Title cache forgets deleted transcripts and those older than `--days`
