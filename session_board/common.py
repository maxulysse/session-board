"""Helpers the tool readers share."""

import json
import os
from datetime import datetime
from pathlib import Path

HOME = Path.home()


def start_time(pid):
    """Process start time, field 22 of /proc/<pid>/stat; Claude Code records it as procStart."""
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def pid_alive(pid, name, proc_start=None):
    """True if pid runs. On Linux it must also be the tool's process, `name` in its command line: a dead session's
    PID can be reused."""
    if Path("/proc/self").exists():
        try:
            if proc_start:
                return start_time(pid) == str(proc_start)
            return name in Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # runs, under another user
        pass
    return True


def iso_time(stamp):
    """Epoch seconds from an ISO 8601 time such as 2026-08-26T13:01:03.385Z."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def read_config(path, default):
    """JSON from path, or default when the file is missing, broken or of another type."""
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return default
    return raw if isinstance(raw, type(default)) else default


def records(path):
    """The JSON objects of a JSON Lines file, skipping broken lines such as the one a tool is writing."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield record


def since_change(changes):
    """The last state of (state, stamp) pairs, and the stamp of the pair that changed to it."""
    state = since = None
    for new, stamp in changes:
        if new != state:
            state, since = new, stamp
    return state, since


def merge(live, recent):
    """Running sessions, filled in from the recent session of the same id, then the other recent ones."""
    recent = {s["id"]: s for s in recent}
    for s in live:
        r = recent.pop(s["id"], {})
        s["name"] = r.get("name") or s["name"]  # the recent title first: Claude Code's live name is a label like repo-12
        s["cwd"] = s["cwd"] or r.get("cwd")
    return live + list(recent.values())
