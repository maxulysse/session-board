import json
import os
import shutil
import sqlite3
import subprocess
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import session_board as sb

PROC = Path("/proc/self").exists()  # PID-reuse checks need /proc (Linux)


def jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()  # macOS: /var is a symlink, and projects folders are resolved
        claude = subprocess.Popen(["claude", "30"], executable=shutil.which("sleep"))  # a process named claude
        self.addCleanup(claude.kill)
        self.claude_pid = claude.pid
        cfg = self.cfg = self.tmp / ".claude"
        (cfg / "sessions").mkdir(parents=True)
        (cfg / "sessions/1.json").write_text(json.dumps(
            {"pid": claude.pid, "sessionId": "live1", "status": "idle", "cwd": "/w", "statusUpdatedAt": 1000}))
        (cfg / "sessions/2.json").write_text(json.dumps(
            {"pid": 2**22 + 12345, "sessionId": "dead", "status": "idle"}))
        if PROC:
            (cfg / "sessions/3.json").write_text(json.dumps(  # PID reused by another program
                {"pid": os.getpid(), "sessionId": "reused", "status": "idle"}))
        jsonl(cfg / "projects/-w/live1.jsonl", [{"type": "user", "cwd": "/w", "message": {"content": "hi"}},
                                              {"type": "ai-title", "aiTitle": "Live title"}])
        jsonl(cfg / "projects/-w/old1.jsonl", [
            {"type": "user", "cwd": "/w", "message": {"content": [{"type": "tool_result"}]}},
            {"type": "user", "cwd": "/w", "message": {"content": "<command-name>/x</command-name>"}},
            {"type": "user", "cwd": "/w", "message": {"content": "fix the bug\nmore"}},
        ])
        jsonl(cfg / "projects/-w/titled.jsonl", [
            {"type": "user", "cwd": "/w", "message": {"content": "first"}},
            {"type": "ai-title", "aiTitle": "Old title"},
            {"type": "ai-title", "aiTitle": "New title"},
        ])
        jsonl(cfg / "projects/-w/live1/subagents/agent-a.jsonl", [{"type": "user"}])
        (cfg / "projects/-w/live1/subagents/agent-a.meta.json").write_text(
            json.dumps({"agentType": "Explore", "description": "find X"}))  # no "finished" while it runs
        jsonl(cfg / "projects/-w/live1/subagents/agent-b.jsonl", [{"type": "user"}])
        (cfg / "projects/-w/live1/subagents/agent-b.meta.json").write_text(json.dumps({"finished": True}))
        self.repo = self.tmp / "repo"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "sub").mkdir()
        jsonl(cfg / "projects/-r/inrepo.jsonl", [{"type": "user", "cwd": str(self.repo / "sub"), "message": {"content": "x"}}])
        jsonl(cfg / "projects/-old/renamed.jsonl", [{"type": "user", "cwd": "/old/sub", "message": {"content": "y"}}])
        self.aliases = self.tmp / "aliases.json"
        self.ignore = self.tmp / "ignore.json"

        self.db = self.tmp / "opencode.db"
        con = sqlite3.connect(self.db)
        now_ms = int(time.time() * 1000)
        for t in ("session", "session_v2"):
            con.execute(f"create table {t} (id text, parent_id text, title text, directory text, time_updated int)")
        con.execute("insert into session values ('oc1', null, 'v1 title', '/o', ?)", (now_ms - 5000,))
        con.execute("insert into session_v2 values ('oc1', null, 'v2 title', '/o', ?)", (now_ms,))
        con.execute("insert into session_v2 values ('child', 'oc1', 'sub', '/o', ?)", (now_ms,))
        con.execute("insert into session_v2 values ('ancient', null, 'x', '/o', 0)")
        con.commit()
        con.close()

    def sessions(self, config_dirs=None):
        snap = sb.snapshot(config_dirs or [self.cfg], days=1, opencode_db=self.db, aliases_file=self.aliases,
                           ignore_file=self.ignore)
        return {s["id"]: s for s in snap["sessions"]}

    def test_live_sessions(self):
        live = {k: s for k, s in self.sessions().items() if s["state"] != "recent"}
        self.assertEqual([(k, s["state"], s["account"], s["time"], s["name"]) for k, s in live.items()],
                         [("live1", "waiting", "claude", 1.0, "Live title")])  # not dead, not reused

    @unittest.skipUnless(PROC, "needs /proc")
    def test_shell_status_and_process_start(self):
        start = sb.start_time(self.claude_pid)
        for name, proc_start in (("same", start), ("reused", "1")):
            (self.cfg / f"sessions/{name}.json").write_text(json.dumps(
                {"pid": self.claude_pid, "sessionId": name, "status": "shell", "procStart": proc_start}))
        sessions = self.sessions()
        self.assertEqual(sessions["same"]["state"], "working")
        self.assertNotIn("reused", sessions)  # a new claude process got the dead session's PID

    def test_live_session_without_status_time(self):
        (self.cfg / "sessions/1.json").write_text(json.dumps({"pid": self.claude_pid, "sessionId": "live1", "status": "busy"}))
        live = self.sessions()["live1"]
        self.assertEqual((live["state"], live["time"]), ("working", None))

    def test_old_and_deleted_transcripts_leave_the_cache(self):
        self.sessions()
        old, deleted = self.cfg / "projects/-w/old1.jsonl", self.cfg / "projects/-w/titled.jsonl"
        self.assertTrue({old, deleted} <= sb._title_cache.keys())
        two_days_ago = time.time() - 2 * 86400
        os.utime(old, (two_days_ago, two_days_ago))
        deleted.unlink()
        sessions = self.sessions()
        self.assertNotIn("old1", sessions)
        self.assertNotIn("titled", sessions)
        self.assertFalse({old, deleted} & sb._title_cache.keys())

    def test_titles_and_cwd(self):
        sessions = self.sessions()
        self.assertEqual({k for k, s in sessions.items() if s["state"] == "recent"},
                         {"old1", "titled", "oc1", "inrepo", "renamed"})
        self.assertEqual(sessions["old1"]["name"], "fix the bug")
        self.assertEqual(sessions["old1"]["cwd"], "/w")
        self.assertEqual(sessions["titled"]["name"], "New title")

    def test_subagents(self):
        sessions = self.sessions()
        self.assertEqual(sorted((a["running"], a["description"] or "") for a in sessions["live1"]["agents"]),
                         [(False, ""), (True, "find X")])
        self.assertEqual([a["description"] for a in sessions["oc1"]["agents"]], ["sub"])
        jsonl(self.cfg / "projects/-w/old1/subagents/agent-c.jsonl", [{"type": "user"}])
        (self.cfg / "projects/-w/old1/subagents/agent-c.meta.json").write_text("{}")  # its session died
        self.assertEqual([a["running"] for a in self.sessions()["old1"]["agents"]], [False])
        (self.cfg / "sessions/1.json").write_text(json.dumps(  # resumed after agent-a's run died
            {"pid": self.claude_pid, "sessionId": "live1", "status": "idle", "startedAt": (time.time() + 60) * 1000}))
        self.assertEqual([a["running"] for a in self.sessions()["live1"]["agents"]], [False, False])

    def test_symlinked_projects_scanned_once(self):
        pro = self.tmp / ".claude-pro"
        pro.mkdir()
        (pro / "projects").symlink_to(self.cfg / "projects")
        sessions = self.sessions([self.cfg, pro])
        self.assertEqual(len(sessions["live1"]["agents"]), 2)
        self.assertEqual(len(sessions), 6)

    def test_projects_and_aliases(self):
        for bad in ("{bad", "[]", '{"/a": null}'):
            self.aliases.write_text(bad)
            self.assertEqual(sb.load_aliases(self.aliases), {})
        self.aliases.write_text(json.dumps({"/old/": str(self.repo)}))
        sessions = self.sessions()
        self.assertEqual(sessions["inrepo"]["project"], str(self.repo))
        self.assertEqual(sessions["renamed"]["project"], str(self.repo))
        self.assertEqual(sessions["old1"]["project"], "/w")
        aliases = {"/old": "/new", "/old/b": "/b"}
        self.assertEqual([sb.apply_alias(c, aliases) for c in ("/old", "/old/a", "/older/a", "/old/b/c")],
                         ["/new", "/new/a", "/older/a", "/b/c"])
        self.assertEqual(sb.project_of(None), "?")
        nested = self.repo / ".delta/worktrees/x/repo"
        nested.mkdir(parents=True)
        (nested / ".git").write_text("gitdir: /elsewhere")
        self.assertEqual(sb.project_of(str(nested / "sub")), str(self.repo))

    def test_ignore(self):
        everything = set(self.sessions())
        for bad in ("{bad", "[]", '{"folders": "/w", "sessions": "x"}', '{"sessions": [{}]}'):
            self.ignore.write_text(bad)
            self.assertEqual(set(self.sessions()), everything)
        self.ignore.write_text(json.dumps({"folders": [str(self.tmp / "re*")], "sessions": ["titled", "oc1"]}))
        self.aliases.write_text(json.dumps({"/old": str(self.repo)}))
        self.assertEqual(set(self.sessions()), {"live1", "old1"})  # inrepo, and renamed through its alias, are in repo/

    def test_config_dirs(self):
        for d in ("home/.claude/projects", "home/.claude-pro/projects", "home/.claude-empty", "custom/projects"):
            (self.tmp / d).mkdir(parents=True)
        home = self.tmp / "home"
        with mock.patch.object(sb, "HOME", home), mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp / "custom")}):
            self.assertCountEqual(sb.config_dirs(), [home / ".claude", home / ".claude-pro", self.tmp / "custom"])

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_unreadable_transcript(self):
        (self.cfg / "projects/-w/old1.jsonl").chmod(0)
        self.addCleanup((self.cfg / "projects/-w/old1.jsonl").chmod, 0o644)
        self.assertNotIn("old1", self.sessions())

    def test_opencode(self):
        self.assertEqual(self.sessions()["oc1"]["name"], "v2 title")
        broken = self.tmp / "broken.db"
        broken.write_text("not a database")
        self.assertEqual(sb.recent_opencode(broken, 0), [])


class KeyTest(unittest.TestCase):
    def test_every_request_needs_the_key(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), sb.Handler)
        server.key = "s3cret"
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        for headers, query in (({}, ""), ({"X-Key": "wrong"}, ""), ({}, "?key=wrong")):
            with self.assertRaises(HTTPError) as e:
                urlopen(Request(url + query, headers=headers))
            self.assertEqual(e.exception.code, 403)
        self.assertEqual(urlopen(Request(url, headers={"X-Key": "s3cret"})).status, 200)
        self.assertEqual(urlopen(url + "?key=s3cret").status, 200)
        with self.assertRaises(HTTPError) as e:
            urlopen(url + "nope?key=s3cret")
        self.assertEqual(e.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
