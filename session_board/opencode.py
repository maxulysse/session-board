"""opencode: sessions from its SQLite DB, read-only; running ones from the folders of opencode processes."""

import glob
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .common import HOME

DB = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share") / "opencode/opencode.db"


def running_cwds():
    """Folders of running opencode TUIs, one entry each (Linux only, through /proc); `opencode serve` runs no session."""
    cwds = []
    for d in glob.glob("/proc/[0-9]*"):
        try:
            argv = Path(d, "cmdline").read_bytes().split(b"\0")
            if os.path.basename(argv[0]) == b"opencode" and b"serve" not in argv:
                cwds.append(os.readlink(f"{d}/cwd"))
        except OSError:  # ended since the glob, or another user's
            continue
    return cwds


def sessions(db, since):
    """Sessions updated after `since`; the newest one in the folder of each running opencode is live.

    A live session works from time_busy, when its turn began, until time_idle, when the turn ended."""
    if not db.is_file():
        return []
    try:  # a lock, or a schema change in a new opencode version, must not break the board
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)) as con:
            tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
            v2 = {r[1] for r in con.execute("pragma table_info(session_v2)")}
            turn = lambda t: ("time_busy, time_idle" if t == "session_v2" and {"time_busy", "time_idle"} <= v2
                              else "null as time_busy, null as time_idle")
            union = " union all ".join(f"select id, parent_id, title, directory, time_updated, {turn(t)} from {t}"
                                       for t in ("session", "session_v2") if t in tables)
            # a session in both tables: max() picks the newer row's columns
            rows = con.execute(f"select id, parent_id, title, directory, max(time_updated), time_busy, time_idle "
                               f"from ({union}) where time_updated >= ? group by id order by 5 desc",
                               (int(since * 1000),)).fetchall()
    except sqlite3.Error:
        return []
    children = {}
    for _, parent, title, *_ in rows:
        if parent is not None:
            children.setdefault(parent, []).append(title)
    # shortcut: nothing records which session an opencode process holds, so a resumed older session in a folder
    # shows the newest one as live; read the process's session if opencode starts recording it
    cwds = running_cwds()
    out = []
    for sid, parent, title, directory, updated, busy, idle in rows:
        if parent is not None:
            continue
        s = {"tool": "opencode", "id": sid, "name": title, "cwd": directory, "state": "recent", "time": updated / 1000,
             "agents": [{"type": "subsession", "description": t, "running": False} for t in children.get(sid, [])]}
        if directory in cwds:
            cwds.remove(directory)
            busy, idle = busy or 0, idle or 0
            s["state"] = "working" if busy > idle else "waiting"
            s["time"] = max(busy, idle) / 1000 or s["time"]
        out.append(s)
    return out
