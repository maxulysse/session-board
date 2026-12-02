import json
import os
import shutil
import sqlite3
import subprocess
import threading
import time
import unittest
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import session_board as sb
from session_board import claude, common, copilot, opencode, vibe

PROC = Path("/proc/self").exists()  # PID-reuse checks need /proc (Linux)


def fake_process(test, name, cwd=None):
    """A process whose command line is `name 30`, like the tool's own; killed and reaped at cleanup."""
    proc = subprocess.Popen([name, "30"], executable=shutil.which("sleep"), cwd=cwd)
    test.addCleanup(proc.wait)
    test.addCleanup(proc.kill)  # cleanups run last in, first out: kill, then wait
    return proc


def jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()  # macOS: /var is a symlink, and projects folders are resolved
        self.claude_pid = fake_process(self, "claude").pid
        cfg = self.cfg = self.tmp / ".claude"
        (cfg / "sessions").mkdir(parents=True)
        (cfg / "sessions/1.json").write_text(json.dumps(
            {"pid": self.claude_pid, "sessionId": "live1", "status": "idle", "cwd": "/w", "statusUpdatedAt": 1000}))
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
        sources = [(claude.sessions, config_dirs or [self.cfg]), (opencode.sessions, self.db),
                   (copilot.sessions, self.tmp / "copilot"), (vibe.sessions, self.tmp / "vibe")]
        snap = sb.snapshot(sources, days=1, aliases_file=self.aliases, ignore_file=self.ignore)
        return {s["id"]: s for s in snap["sessions"]}

    def test_live_sessions(self):
        live = {k: s for k, s in self.sessions().items() if s["state"] != "recent"}
        self.assertEqual([(k, s["state"], s["account"], s["time"], s["name"]) for k, s in live.items()],
                         [("live1", "waiting", "claude", 1.0, "Live title")])  # not dead, not reused

    @unittest.skipUnless(PROC, "needs /proc")
    def test_shell_status_and_process_start(self):
        start = common.start_time(self.claude_pid)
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
        self.assertTrue({old, deleted} <= claude._title_cache.keys())
        two_days_ago = time.time() - 2 * 86400
        os.utime(old, (two_days_ago, two_days_ago))
        deleted.unlink()
        sessions = self.sessions()
        self.assertNotIn("old1", sessions)
        self.assertNotIn("titled", sessions)
        self.assertFalse({old, deleted} & claude._title_cache.keys())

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
        with mock.patch.object(claude, "HOME", home), mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.tmp / "custom")}):
            self.assertCountEqual(claude.config_dirs(), [home / ".claude", home / ".claude-pro", self.tmp / "custom"])

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_unreadable_transcript(self):
        (self.cfg / "projects/-w/old1.jsonl").chmod(0)
        self.addCleanup((self.cfg / "projects/-w/old1.jsonl").chmod, 0o644)
        self.assertNotIn("old1", self.sessions())

    def test_failing_reader_skips_only_its_tool(self):
        def broken(root, since):
            raise TypeError("a new file format")
        with mock.patch("sys.stderr"):
            snap = sb.snapshot([(broken, None), (opencode.sessions, self.db)], days=1,
                               aliases_file=self.aliases, ignore_file=self.ignore)
        self.assertEqual([s["id"] for s in snap["sessions"]], ["oc1"])

    def test_opencode(self):
        self.assertEqual(self.sessions()["oc1"]["name"], "v2 title")
        broken = self.tmp / "broken.db"
        broken.write_text("not a database")
        self.assertEqual(opencode.sessions(broken, 0), [])


@unittest.skipUnless(PROC, "needs /proc")
class CopilotTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / ".copilot"
        self.proj = self.root.parent / "proj"
        self.proj.mkdir(parents=True)
        self.root.mkdir()
        con = sqlite3.connect(self.root / "session-store.db")
        con.execute("create table sessions (id text, cwd text, repository text, host_type text, branch text, summary text, "
                    "created_at text, updated_at text)")
        stamp = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))
        con.execute("insert into sessions values ('a', ?, null, 'github', null, 'Fix login', ?, ?)", (str(self.proj), stamp(0), stamp(time.time())))
        con.execute("insert into sessions values ('old', '/x', null, 'github', null, 'Old', ?, ?)", (stamp(0), stamp(0)))
        con.commit()
        con.close()
        for sid in ("older", "a"):
            d = self.root / "session-state" / sid
            d.mkdir(parents=True)
            (d / "workspace.yaml").write_text(f"id: {sid}\ncwd: {self.proj}\n")
            jsonl(d / "events.jsonl", [{"type": "session.start", "timestamp": "2026-01-01T00:00:00.000Z"}])

    def events(self, *types):
        with open(self.root / "session-state/a/events.jsonl", "a") as fh:
            fh.writelines(json.dumps({"type": t, "timestamp": "2026-01-01T00:00:05.000Z"}) + "\n" for t in types)

    def sessions(self):
        return {s["id"]: s for s in copilot.sessions(self.root, time.time() - 86400)}

    def test_history_and_live_states(self):
        self.assertEqual(self.sessions()["a"]["state"], "recent")  # no lock
        copilot_proc = fake_process(self, "copilot")
        (self.root / f"session-state/older/inuse.{os.getpid()}.lock").touch()  # stale: its PID is not copilot
        (self.root / f"session-state/a/inuse.{copilot_proc.pid}.lock").touch()
        self.events("user.message", "assistant.turn_start", "permission.requested")
        s = self.sessions()
        self.assertEqual((s["a"]["state"], s["a"]["name"], s["a"]["time"]), ("waiting", "Fix login", common.iso_time("2026-01-01T00:00:05Z")))
        self.assertEqual(s["a"]["cwd"], str(self.proj))
        self.assertNotIn("older", s)
        self.assertNotIn("old", s)
        self.events("permission.completed", "tool.execution_start")
        self.assertEqual(self.sessions()["a"]["state"], "working")
        self.events("assistant.turn_end")
        self.assertEqual(self.sessions()["a"]["state"], "waiting")
        self.events("session.shutdown")
        self.assertEqual(self.sessions()["a"]["state"], "recent")

    def test_bad_time_drops_only_its_row(self):
        with closing(sqlite3.connect(self.root / "session-store.db")) as con:
            con.execute("insert into sessions values ('bad', '/x', null, 'github', null, 'Bad', '', '9999-bad')")
            con.commit()
        self.assertEqual(set(self.sessions()), {"a"})


@unittest.skipUnless(PROC, "needs /proc")
class OpencodeLiveTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.proj = self.tmp / "proj"
        self.proj.mkdir()
        self.db = self.tmp / "opencode.db"
        con = sqlite3.connect(self.db)
        con.execute("create table session_v2 (id text, parent_id text, title text, directory text, time_updated int, "
                    "time_busy int, time_idle int)")
        now_ms = int(time.time() * 1000)
        con.execute("insert into session_v2 values ('new', null, 'New', ?, ?, 5000, 9000)", (str(self.proj), now_ms))
        con.execute("insert into session_v2 values ('old', null, 'Old', ?, ?, null, null)", (str(self.proj), now_ms - 1000))
        con.commit()
        self.con = con
        self.addCleanup(con.close)

    def sessions(self):
        return {s["id"]: s for s in opencode.sessions(self.db, time.time() - 86400)}

    def test_newest_session_in_a_running_opencode_folder_is_live(self):
        self.assertEqual(self.sessions()["new"]["state"], "recent")
        fake_process(self, "opencode", cwd=self.proj)
        s = self.sessions()
        self.assertEqual((s["new"]["state"], s["new"]["time"]), ("waiting", 9.0))
        self.assertEqual(s["old"]["state"], "recent")
        self.assertNotIn("busy", s["new"])
        self.con.execute("update session_v2 set time_busy = 10000 where id = 'new'")
        self.con.commit()
        self.assertEqual(self.sessions()["new"]["state"], "working")


@unittest.skipUnless(PROC, "needs /proc")
class VibeTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "session"
        (self.root / "active").mkdir(parents=True)
        (self.root / ".session_index.json").write_text(json.dumps({
            "session_x": {"session_id": "legacy", "cwd": "/w", "title": "Legacy", "parent_session_id": None,
                          "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())},
            "session_y": {"session_id": "ancient", "cwd": "/w", "title": "x", "updated_at": "2020-01-01T00:00:00+00:00"}}))
        self.unified = self.root / "unified/a"
        (self.unified / "journal").mkdir(parents=True)
        now = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        (self.unified / "meta.json").write_text(json.dumps({
            "session_id": "a", "parent_session_id": None, "title": "Meta title", "start_time": now, "end_time": None,
            "environment": {"working_directory": "/proj"}}))
        self.journal = self.unified / "journal/0000000000000001.jsonl"
        self.journal.touch()

    def events(self, *events):
        with open(self.journal, "a") as fh:
            fh.writelines(json.dumps(e) + "\n" for e in events)

    def envelope(self, status, ms):
        return {"type": "projection_delta", "payload": {"delta": [{"op": "set_envelope", "state": {
            "session": {"status": {"type": status}, "title": "Live title", "updatedAt": ms}}}]}}

    def sessions(self):
        return {s["id"]: s for s in vibe.sessions(self.root, time.time() - 86400)}

    def test_history_and_live_states(self):
        s = self.sessions()
        self.assertEqual((s["a"]["state"], s["a"]["name"], s["a"]["cwd"]), ("recent", "Meta title", "/proj"))
        self.assertEqual(s["legacy"]["name"], "Legacy")
        self.assertNotIn("ancient", s)
        vibe_proc = fake_process(self, "vibe")
        lock = lambda sid, pid: (self.root / f"active/{sid}.lock.json").write_text(
            json.dumps({"session_id": sid, "process_id": pid}))
        lock("a", vibe_proc.pid)
        lock("legacy", os.getpid())  # stale: its PID is not vibe
        self.events(self.envelope("running", 5000))
        s = self.sessions()
        self.assertEqual((s["a"]["state"], s["a"]["time"], s["a"]["name"], s["a"]["cwd"]), ("working", 5.0, "Meta title", "/proj"))
        self.assertEqual(s["legacy"]["state"], "recent")
        self.events({"type": "callback_registered", "payload": {"kind": "approval", "callback_id": "c1",
                                                                 "routing": {"createdAt": 6000}}})
        self.assertEqual((self.sessions()["a"]["state"], self.sessions()["a"]["time"]), ("waiting", 6.0))
        self.events({"type": "callback_resolved", "payload": {"callback_id": "c1"}}, self.envelope("running", 7000))
        self.assertEqual(self.sessions()["a"]["state"], "working")
        self.journal.with_name("0000000000000002.jsonl").write_text(json.dumps(self.envelope("idle", 9000)) + "\n{partial")
        self.assertEqual((self.sessions()["a"]["state"], self.sessions()["a"]["time"]), ("waiting", 9.0))


class KeyTest(unittest.TestCase):
    def test_every_request_but_d3_needs_the_key(self):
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
        self.assertEqual(urlopen(url + "d3-force.min.js").status, 200)  # public library code: the only route without the key
        with self.assertRaises(HTTPError) as e:
            urlopen(url + "api/snapshot")
        self.assertEqual(e.exception.code, 403)
        with self.assertRaises(HTTPError) as e:
            urlopen(url + "nope?key=s3cret")
        self.assertEqual(e.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
