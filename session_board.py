"""Local browser view of Claude Code and opencode sessions.

    python3 session_board.py [--port N] [--days N] [--no-open]

Reads only local files: live sessions from ~/.claude*/sessions/*.json,
transcripts from ~/.claude*/projects, opencode sessions from its SQLite DB
(read-only). Serves one page on 127.0.0.1; every request needs the random key
printed in the URL.
"""

import argparse
import glob
import hmac
import json
import os
import secrets
import signal
import sqlite3
import tempfile
import time
import webbrowser
from contextlib import closing
from fnmatch import fnmatch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HOME = Path.home()
PAGE = Path(__file__).with_name("index.html")
OPENCODE_DB = HOME / ".local/share/opencode/opencode.db"
ALIASES = HOME / ".config/session-board/aliases.json"
IGNORE = HOME / ".config/session-board/ignore.json"
_title_cache = {}


def start_time(pid):
    """Process start time, field 22 of /proc/<pid>/stat; Claude Code records it as procStart."""
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]


def pid_alive(pid, proc_start=None):
    """True if pid runs. On Linux it must also be the session's process: a crashed session's PID can be reused."""
    if Path("/proc/self").exists():
        try:
            if proc_start:
                return start_time(pid) == str(proc_start)
            return b"claude" in Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # runs, under another user
        pass
    return True


def live_claude(config_dirs):
    """Running Claude Code sessions, from each config dir's sessions/*.json."""
    out = []
    for cfg in config_dirs:
        for f in glob.glob(str(cfg / "sessions/*.json")):
            try:
                d = json.loads(Path(f).read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(d.get("pid"), int) or not pid_alive(d["pid"], d.get("procStart")):
                continue
            changed = d.get("statusUpdatedAt") or d.get("updatedAt")
            out.append({
                "tool": "claude", "account": cfg.name.lstrip("."), "id": d.get("sessionId"),
                "name": d.get("name"), "cwd": d.get("cwd"),
                "state": "working" if d.get("status") in ("busy", "shell") else "waiting",
                "time": changed / 1000 if changed else None, "started": (d.get("startedAt") or 0) / 1000,
            })
    return out


def transcript_info(path):
    """Title and cwd of one transcript."""
    title = first_prompt = cwd = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            # cheap substring test first: most lines are never parsed (~30 ms for a 60 MB transcript)
            if '"ai-title"' not in line and (first_prompt or '"user"' not in line):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "ai-title":
                title = d.get("aiTitle") or title
            elif d.get("type") == "user" and not d.get("isSidechain"):
                cwd = cwd or d.get("cwd")
                content = (d.get("message") or {}).get("content")
                # tool results and injected <command-...> blocks are not prompts
                if isinstance(content, str) and content.strip() and not content.startswith("<"):
                    first_prompt = content.strip().splitlines()[0][:100]
    return {"title": title or first_prompt, "cwd": cwd}


def recent_claude(projects, since):
    """Top-level transcripts touched after `since` (subagent transcripts live in subfolders).

    Titles are cached by mtime and size; the cache holds only this scan's transcripts."""
    global _title_cache
    out = []
    cache = {}
    for d in projects:
        for f in glob.glob(str(d / "*/*.jsonl")):
            path = Path(f)
            try:
                st = path.stat()
                if st.st_mtime < since:
                    continue
                stamp = (st.st_mtime, st.st_size)
                hit = _title_cache.get(path)
                cache[path] = hit if hit and hit[0] == stamp else (stamp, transcript_info(path))
            except OSError:  # deleted by Claude Code's cleanup since the glob, or unreadable
                continue
            info = cache[path][1]
            out.append({"tool": "claude", "id": path.stem, "name": info["title"], "cwd": info["cwd"],
                        "state": "recent", "time": st.st_mtime})
    _title_cache = cache
    return out


def claude_subagents(projects, since, live):
    """Parent session id -> its subagents, from <project>/<session>/subagents/*.meta.json.

    "finished" appears only once an agent ends, and a session that died mid-agent never writes it:
    an agent runs if it has no "finished", its session is in `live` (id -> process start), and it wrote since
    that start: a resumed session keeps the id of its dead run's agents."""
    out = {}
    for d in projects:
        for f in glob.glob(str(d / "*/*/subagents/agent-*.meta.json")):
            path = Path(f)
            try:
                mtime = path.with_name(path.name.replace(".meta.json", ".jsonl")).stat().st_mtime
                if mtime < since:
                    continue
                meta = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            parent = path.parent.parent.name
            out.setdefault(parent, []).append({
                "type": meta.get("agentType"), "description": meta.get("description"),
                "running": parent in live and mtime >= live[parent] and not meta.get("finished")})
    return out


def claude_sessions(config_dirs, since):
    """Running sessions, then the other recent ones, with transcript titles and subagents."""
    # ~/.claude-pro/projects may be a symlink to ~/.claude/projects: scan each folder once
    projects = list(dict.fromkeys((cfg / "projects").resolve() for cfg in config_dirs))
    recent = {s["id"]: s for s in recent_claude(projects, since)}
    sessions = live_claude(config_dirs)
    agents = claude_subagents(projects, since, {s["id"]: s.pop("started") for s in sessions})
    for s in sessions:
        s["name"] = recent.pop(s["id"], {}).get("name") or s["name"]
    sessions += recent.values()
    for s in sessions:
        s["agents"] = agents.get(s["id"], [])
    return sessions


def recent_opencode(db, since):
    if not db.is_file():
        return []
    try:  # a lock, or a schema change in a new opencode version, must not break the board
        with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)) as con:
            tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
            union = " union all ".join(f"select id, parent_id, title, directory, time_updated from {t}"
                                       for t in ("session", "session_v2") if t in tables)
            # a session in both tables: max() picks the newer row's columns
            rows = con.execute(f"select id, parent_id, title, directory, max(time_updated) from ({union}) "
                               "where time_updated >= ? group by id", (int(since * 1000),)).fetchall()
    except sqlite3.Error:
        return []
    children = {}
    for _, parent, title, _, _ in rows:
        if parent is not None:
            children.setdefault(parent, []).append(title)
    return [{"tool": "opencode", "id": sid, "name": title, "cwd": directory, "state": "recent",
             "time": updated / 1000,
             "agents": [{"type": "subsession", "description": t, "running": False} for t in children.get(sid, [])]}
            for sid, parent, title, directory, updated in rows if parent is None]


def read_config(path, default):
    """JSON from path, or default when the file is missing, broken or of another type."""
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return default
    return raw if isinstance(raw, type(default)) else default


def load_aliases(path=ALIASES):
    """{"~/old/folder": "~/new/folder"}: sessions under a renamed folder count as the new one."""
    return {os.path.expanduser(k).rstrip("/"): os.path.expanduser(v).rstrip("/")
            for k, v in read_config(path, {}).items() if isinstance(v, str)}


def apply_alias(cwd, aliases):
    for old in sorted(aliases, key=len, reverse=True):  # the most specific alias wins
        if cwd == old or cwd.startswith(old + "/"):
            return aliases[old] + cwd[len(old):]
    return cwd


def load_ignore(path=IGNORE):
    """{"folders": ["~/workspace/tmp-*"], "sessions": ["<session id>"]}: a test for sessions to leave off the board.

    The test takes a session id and its folder after aliases; a folder pattern also covers its subfolders."""
    raw = read_config(path, {})
    strings = lambda v: [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
    folders = [os.path.expanduser(f).rstrip("/") for f in strings(raw.get("folders"))]
    ids = set(strings(raw.get("sessions")))

    def ignored(sid, folder):
        if sid in ids:
            return True
        return bool(folder) and any(fnmatch(folder, f) or fnmatch(folder, f + "/*") for f in folders)
    return ignored


def project_of(cwd):
    """The outermost git work tree holding cwd, else cwd itself.

    A checkout nested in a repo, like Delta's .delta/worktrees/<id>/<repo>, joins that repo."""
    if not cwd:
        return "?"
    p = Path(cwd)
    repos = [str(d) for d in (p, *p.parents) if (d / ".git").exists() and d != HOME]
    return repos[-1] if repos else cwd


def snapshot(config_dirs, days, opencode_db=OPENCODE_DB, aliases_file=ALIASES, ignore_file=IGNORE):
    """Every session to show: state is waiting, working or recent; time is when that state began."""
    now = time.time()
    since = now - days * 86400
    aliases = load_aliases(aliases_file)  # config is read every time, so edits apply without a restart
    ignored = load_ignore(ignore_file)
    sessions = []
    for s in claude_sessions(config_dirs, since) + recent_opencode(opencode_db, since):
        folder = apply_alias(s["cwd"], aliases) if s["cwd"] else None
        if not ignored(s["id"], folder):
            s["project"] = project_of(folder)
            sessions.append(s)
    sessions.sort(key=lambda s: -(s["time"] or 0))
    return {"now": now, "home": str(HOME), "days": days, "sessions": sessions}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        given = self.headers.get("X-Key") or parse_qs(url.query).get("key", [""])[0]
        if not hmac.compare_digest(given.encode(), self.server.key.encode()):
            return self._send(403, b"forbidden")
        if url.path == "/":
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if url.path == "/api/snapshot":
            data = snapshot(self.server.config_dirs, self.server.days)
            return self._send(200, json.dumps(data).encode(), "application/json")
        self._send(404, b"not found")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--port", type=int, default=0, help="default: a free port")
    p.add_argument("--days", type=float, default=14, help="how far back recent sessions go")
    p.add_argument("--no-open", action="store_true", help="print the URL, do not open a browser")
    args = p.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.key = secrets.token_urlsafe(24)
    server.days = args.days
    server.config_dirs = sorted(d for d in HOME.glob(".claude*") if (d / "projects").is_dir())
    url = f"http://127.0.0.1:{server.server_address[1]}/?key={server.key}"
    print(url, flush=True)
    if not args.no_open:
        # a private redirect page, so the key stays out of the browser's command line, which every user can read
        fd, redirect = tempfile.mkstemp(prefix=".session-board-", suffix=".html", dir=HOME)
        with os.fdopen(fd, "w") as fh:
            fh.write(f'<meta http-equiv="refresh" content="0;url={url}">')
        webbrowser.open(Path(redirect).as_uri())
    for sig in (signal.SIGTERM, signal.SIGHUP):  # stop like Ctrl-C, so the redirect page is removed
        signal.signal(sig, signal.default_int_handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if not args.no_open:
            os.unlink(redirect)


if __name__ == "__main__":
    main()
