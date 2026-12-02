"""Local browser view of Claude Code, opencode, Copilot CLI and Mistral Vibe sessions.

    session-board [--port N] [--days N] [--no-open]

Reads only each tool's local files, never writes them: see claude.py, opencode.py, copilot.py and vibe.py.
Serves one page on 127.0.0.1; every request but the bundled d3-force script needs the random key printed in the URL.
"""

import argparse
import hmac
import json
import os
import secrets
import sys
import time
import webbrowser
from fnmatch import fnmatch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import claude, copilot, opencode, vibe
from .common import HOME, read_config

PAGE = Path(__file__).with_name("index.html")
D3 = Path(__file__).with_name("d3-force.min.js")
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "session-board"
ALIASES = CONFIG / "aliases.json"
IGNORE = CONFIG / "ignore.json"
_reported = set()  # reader errors already printed


def sources():
    """(reader, root) for each tool: reader(root, since) returns its sessions updated since then."""
    return [(claude.sessions, claude.config_dirs()), (opencode.sessions, opencode.DB),
            (copilot.sessions, copilot.ROOT), (vibe.sessions, vibe.ROOT)]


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


def snapshot(sources, days, aliases_file=ALIASES, ignore_file=IGNORE):
    """Every session to show: state is waiting, working or recent; time is when that state began."""
    now = time.time()
    since = now - days * 86400
    aliases = load_aliases(aliases_file)  # config is read every time, so edits apply without a restart
    ignored = load_ignore(ignore_file)
    sessions = []
    for read, root in sources:
        try:
            found = read(root, since)
        except Exception as e:  # one tool's new file format must not take the others off the board
            if repr(e) not in _reported:  # once, not every 5 s
                _reported.add(repr(e))
                print(f"session-board: skipped {read.__module__}: {e!r}", file=sys.stderr, flush=True)
            continue
        for s in found:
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
        if url.path == "/d3-force.min.js":  # public library code, needs no key
            return self._send(200, D3.read_bytes(), "text/javascript; charset=utf-8")
        given = self.headers.get("X-Key") or parse_qs(url.query).get("key", [""])[0]
        if not hmac.compare_digest(given.encode(), self.server.key.encode()):
            return self._send(403, b"forbidden")
        if url.path == "/":
            return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if url.path == "/api/snapshot":
            data = snapshot(self.server.sources, self.server.days)
            return self._send(200, json.dumps(data).encode(), "application/json")
        self._send(404, b"not found")


def main():
    if os.name == "nt":  # os.kill(pid, 0) in pid_alive ends the process on Windows
        sys.exit("session-board runs on Linux and macOS")
    p = argparse.ArgumentParser(prog="session-board", description=__doc__.splitlines()[0])
    p.add_argument("--port", type=int, default=0, help="default: a free port")
    p.add_argument("--days", type=float, default=14, help="how far back recent sessions go")
    p.add_argument("--no-open", action="store_true", help="print the URL, do not open a browser")
    args = p.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.key = secrets.token_urlsafe(24)
    server.days = args.days
    server.sources = sources()
    url = f"http://127.0.0.1:{server.server_address[1]}/?key={server.key}"
    print(url, flush=True)
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
