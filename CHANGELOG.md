# Changelog

## v0.1.0

### Added

- Local browser board of running and recent Claude Code and opencode sessions
- **Now** and **History** scopes, each as a **Map** or **Kanban** view
- Sessions grouped by git work tree project
- Claude Code subagents and opencode subsessions shown per session
- Folder aliases in `~/.config/session-board/aliases.json` for renamed folders
- MIT license

### Changed

- Server sends one session list; each session has a state and time
- Page stops polling while its tab is hidden
- Legend labels blue dots "agent running"

### Fixed

- Board stays up on opencode database, transcript and alias errors
- Sessions whose PID was reused by another program no longer show as live
- Title cache drops deleted transcripts and those older than `--days`
- Running subagents now show blue; those of ended sessions never do
- Sessions running a shell command show as working, not waiting
- Live check compares process start times, so reused PIDs never count
