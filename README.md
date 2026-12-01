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

"Waiting on you" lists every running session that is not `busy`, longest wait first. The page refreshes every 5 s.

Tests: `python3 -m unittest`
