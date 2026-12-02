# Changelog

## Unreleased

### Fixed

- Map: project names no longer overlap sessions, using bundled d3-force
- Map: project tooltips show the full path
- One tool's unreadable files no longer blank the whole board
- Copilot: a session with a bad time no longer hides the others
- Kanban: day columns follow local midnights across daylight saving changes
- Kanban: running sessions without a time keep a stable order
- Times show whole units: 1m, 10h and 1d, not 60s, 9.9h and 23.9h

## 0.1.1

### Added

- Copilot CLI and Mistral Vibe sessions, running and recent
- Running opencode sessions, waiting or working
- Tool name on each session: map, project details and Kanban cards

### Fixed

- Map and Kanban fit the window under the header, with no page scrollbar

## 0.1.0

### Added

- Local browser board of running and recent Claude Code and opencode sessions
- **Now** and **History** scopes, each as a **Map** or **Kanban** view
- Sessions grouped by project: the outermost git work tree, so nested checkouts join their repo
- Claude Code subagents and opencode subsessions shown per session
- Folder aliases in `aliases.json` for renamed folders
- MIT license
- README screenshots of the Map and Kanban views
- Logo: one light cycling through waiting (pulsing amber), working and ended
- Favicon: amber light counting waiting sessions, else green; grey on History
- Filter box for projects and sessions; sortable project table beside the map
- Ignore list in `ignore.json` for folders and session ids
- Light/dark theme switch; follows the system until used
- Link to the GitHub repository in the page header
- `session-board` command, installable with uv or pipx
- Honors `$CLAUDE_CONFIG_DIR`, `$XDG_DATA_HOME` and `$XDG_CONFIG_HOME`
- CI tests on Linux and macOS, Python 3.10 and 3.13
- Releases publish to PyPI from CI

