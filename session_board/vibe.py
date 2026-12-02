"""Mistral Vibe: sessions from ~/.vibe/logs/session; running ones from active/<id>.lock.json."""

import glob
from pathlib import Path

from .common import HOME, iso_time, merge, pid_alive, read_config, records, since_change

ROOT = HOME / ".vibe/logs/session"


def recent(root, since):
    """Sessions updated after `since`: the older .session_index.json, then the unified store's meta.json."""
    found = {}
    for m in read_config(root / ".session_index.json", {}).values():
        if isinstance(m, dict):
            found[m.get("session_id")] = (m, m.get("cwd"), [m.get("updated_at")])
    for f in glob.glob(str(root / "unified/*/meta.json")):
        m = read_config(Path(f), {})
        found[m.get("session_id")] = (m, (m.get("environment") or {}).get("working_directory"),
                                      [m.get("start_time"), m.get("end_time"), m.get("unseen_at")])
    out = []
    for sid, (m, cwd, stamps) in found.items():
        try:
            updated = max(iso_time(t) for t in stamps if t)
        except (ValueError, AttributeError):  # no time, or a bad one
            continue
        if sid and m.get("parent_session_id") is None and updated >= since:
            out.append({"tool": "vibe", "id": sid, "name": m.get("title"), "cwd": cwd, "state": "recent",
                        "time": updated, "agents": []})
    return out


def state(journal):
    """working or waiting, since when, and the title, from a session's journal folder.

    The last set_envelope holds the session status, running or idle; a turn also waits on approvals it registered."""
    title = None

    def changes():
        nonlocal title
        status, pending, stamp = None, set(), None
        for f in sorted(glob.glob(str(journal / "*.jsonl"))):
            for e in records(f):
                p = e.get("payload") or {}
                try:
                    if e.get("type") == "projection_delta":
                        for d in p.get("delta", []):
                            if d.get("op") == "set_envelope":
                                session = d["state"]["session"]
                                status, title, stamp = session["status"]["type"], session.get("title"), session.get("updatedAt")
                    elif e.get("type") == "callback_registered" and p.get("kind") == "approval":
                        pending.add(p.get("callback_id"))
                        stamp = (p.get("routing") or {}).get("createdAt", stamp)
                    elif e.get("type") == "callback_resolved":
                        pending.discard(p.get("callback_id"))
                except (KeyError, TypeError, AttributeError):  # an event of another shape
                    continue
                if status:
                    yield ("working" if status == "running" and not pending else "waiting"), stamp

    now, since = since_change(changes())
    return now or "waiting", since and since / 1000, title


def live(root):
    """Running sessions: Vibe keeps active/<id>.lock.json with the process_id of each session it runs."""
    out = []
    for f in glob.glob(str(root / "active/*.lock.json")):
        lock = read_config(Path(f), {})
        sid, pid = lock.get("session_id"), lock.get("process_id")
        if not sid or not isinstance(pid, int) or not pid_alive(pid, b"vibe"):  # a stale lock
            continue
        try:
            now, since, title = state(root / "unified" / sid / "journal")
        except OSError:  # ended since the glob
            continue
        out.append({"tool": "vibe", "id": sid, "name": title, "cwd": None, "state": now, "time": since, "agents": []})
    return out


def sessions(root, since):
    """Running sessions, then the other recent ones."""
    return merge(live(root), recent(root, since))
