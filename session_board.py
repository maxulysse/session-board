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
import sqlite3
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HOME = Path.home()
PAGE = Path(__file__).with_name("index.html")
OPENCODE_DB = HOME / ".local/share/opencode/opencode.db"
_title_cache = {}


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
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
            if not isinstance(d.get("pid"), int) or not pid_alive(d["pid"]):
                continue
            out.append({
                "tool": "claude", "account": cfg.name.lstrip("."), "id": d.get("sessionId"),
                "name": d.get("name"), "cwd": d.get("cwd"), "status": d.get("status"),
                "since": (d.get("statusUpdatedAt") or d.get("updatedAt") or 0) / 1000,
            })
    return out


def transcript_info(path):
    """Title and cwd of one transcript, cached by mtime and size."""
    st = path.stat()
    key = (str(path), st.st_mtime, st.st_size)
    if key in _title_cache:
        return _title_cache[key]
    title = first_prompt = cwd = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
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
    info = {"title": title or first_prompt, "cwd": cwd}
    _title_cache[key] = info
    return info


def recent_claude(config_dirs, since):
    """Top-level transcripts touched after `since` (subagent transcripts live in subfolders)."""
    out, seen = [], set()
    for cfg in config_dirs:
        for f in glob.glob(str(cfg / "projects/*/*.jsonl")):
            path = Path(f).resolve()
            if path in seen:  # ~/.claude-pro/projects may be a symlink to ~/.claude/projects
                continue
            seen.add(path)
            mtime = path.stat().st_mtime
            if mtime < since:
                continue
            info = transcript_info(path)
            out.append({"tool": "claude", "id": path.stem, "name": info["title"],
                        "cwd": info["cwd"], "updated": mtime})
    return out


def recent_opencode(db, since):
    if not db.is_file():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        rows = []
        for t in ("session", "session_v2") if "session_v2" in tables else ("session",):
            rows += con.execute(
                f"select id, title, directory, time_updated from {t} "
                "where parent_id is null and time_updated >= ?", (int(since * 1000),)).fetchall()
    finally:
        con.close()
    best = {}
    for sid, title, directory, updated in rows:
        if sid not in best or updated > best[sid]["updated"] * 1000:
            best[sid] = {"tool": "opencode", "id": sid, "name": title, "cwd": directory, "updated": updated / 1000}
    return list(best.values())


def snapshot(config_dirs, days, opencode_db=OPENCODE_DB):
    now = time.time()
    since = now - days * 86400
    live = live_claude(config_dirs)
    live_ids = {s["id"] for s in live}
    recent = [s for s in recent_claude(config_dirs, since) if s["id"] not in live_ids]
    recent += recent_opencode(opencode_db, since)
    recent.sort(key=lambda s: -s["updated"])
    return {"now": now, "home": str(HOME), "days": days, "live": live, "recent": recent}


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
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
