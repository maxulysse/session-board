"""Copilot CLI: sessions from ~/.copilot/session-store.db, read-only; running ones from their inuse.<pid>.lock."""

import glob
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .common import HOME, iso_time, merge, pid_alive, records, since_change

ROOT = HOME / ".copilot"
WAITING = {"session.start", "session.resume", "assistant.turn_end", "permission.requested", "abort"}
WORKING = {"user.message", "assistant.turn_start", "permission.completed"}


def recent(db, since):
    """Sessions, from the terminal and from VS Code, updated after `since`."""
    if not db.is_file():
        return []
    after = datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")  # updated_at is ISO 8601 UTC
    try:  # a lock, or a schema change in a new Copilot version, must not break the board
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)) as con:
            rows = con.execute("select id, summary, cwd, updated_at from sessions where updated_at >= ?", (after,)).fetchall()
    except sqlite3.Error:
        return []
    out = []
    for sid, summary, cwd, updated in rows:
        try:
            out.append({"tool": "copilot", "id": sid, "name": summary or None, "cwd": cwd, "state": "recent",
                        "time": iso_time(updated), "agents": []})
        except (ValueError, AttributeError):  # a bad time drops this row only
            continue
    return out


def state(events):
    """waiting or working, and since when, from a session's events.jsonl; None once it shut down."""
    def changes():
        for e in records(events):
            if e.get("type") == "session.shutdown":
                yield None, None
            elif e.get("type") in WAITING:
                yield "waiting", e.get("timestamp")
            elif e.get("type") in WORKING:
                yield "working", e.get("timestamp")
    now, since = since_change(changes())
    return now, since and iso_time(since)


def live(root):
    """Running sessions: Copilot holds an inuse.<pid>.lock in the folder of each session it runs."""
    out = []
    for f in glob.glob(str(root / "session-state/*/inuse.*.lock")):
        lock = Path(f)
        try:
            if not pid_alive(int(lock.name.split(".")[1]), b"copilot"):  # a stale lock
                continue
            now, since = state(lock.parent / "events.jsonl")
            cwd = re.search(r"^cwd: (.*)$", (lock.parent / "workspace.yaml").read_text(), re.MULTILINE)
        except (OSError, ValueError):  # ended since the glob
            continue
        if now:
            out.append({"tool": "copilot", "id": lock.parent.name, "name": None, "cwd": cwd and cwd[1], "state": now,
                        "time": since, "agents": []})
    return out


def sessions(root, since):
    """Running sessions, then the other recent ones, titled with their summary."""
    return merge(live(root), recent(root / "session-store.db", since))
