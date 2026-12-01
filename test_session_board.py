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
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import session_board as sb


def jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class SnapshotTest(unittest.TestCase):
    def test_live_recent_and_opencode(self):
        claude = subprocess.Popen(["claude", "30"], executable=shutil.which("sleep"))  # a process named claude
        self.addCleanup(claude.kill)
        with TemporaryDirectory() as tmp:
            cfg = Path(tmp) / ".claude"
            (cfg / "sessions").mkdir(parents=True)
            (cfg / "sessions/1.json").write_text(json.dumps(
                {"pid": claude.pid, "sessionId": "live1", "status": "idle", "cwd": "/w", "statusUpdatedAt": 1000}))
            (cfg / "sessions/2.json").write_text(json.dumps(
                {"pid": 2**22 + 12345, "sessionId": "dead", "status": "idle"}))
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
                json.dumps({"agentType": "Explore", "description": "find X", "finished": False}))
            jsonl(cfg / "projects/-w/live1/subagents/agent-b.jsonl", [{"type": "user"}])
            (cfg / "projects/-w/live1/subagents/agent-b.meta.json").write_text(json.dumps({"finished": True}))
            repo = Path(tmp) / "repo"
            (repo / ".git").mkdir(parents=True)
            (repo / "sub").mkdir()
            jsonl(cfg / "projects/-r/inrepo.jsonl", [{"type": "user", "cwd": str(repo / "sub"), "message": {"content": "x"}}])

            db = Path(tmp) / "opencode.db"
            con = sqlite3.connect(db)
            now_ms = int(time.time() * 1000)
            for t in ("session", "session_v2"):
                con.execute(f"create table {t} (id text, parent_id text, title text, directory text, time_updated int)")
            con.execute("insert into session values ('oc1', null, 'v1 title', '/o', ?)", (now_ms - 5000,))
            con.execute("insert into session_v2 values ('oc1', null, 'v2 title', '/o', ?)", (now_ms,))
            con.execute("insert into session_v2 values ('child', 'oc1', 'sub', '/o', ?)", (now_ms,))
            con.execute("insert into session_v2 values ('ancient', null, 'x', '/o', 0)")
            con.commit()
            con.close()

            jsonl(cfg / "projects/-old/renamed.jsonl", [{"type": "user", "cwd": "/old/sub", "message": {"content": "y"}}])
            aliases = Path(tmp) / "aliases.json"
            aliases.write_text("{bad")
            self.assertEqual(sb.load_aliases(aliases), {})
            aliases.write_text("[]")
            self.assertEqual(sb.load_aliases(aliases), {})
            aliases.write_text(json.dumps({"/old/": str(repo)}))

            snap = sb.snapshot([cfg], days=1, opencode_db=db, aliases_file=aliases)
            broken = Path(tmp) / "broken.db"
            broken.write_text("not a database")
            self.assertEqual(sb.recent_opencode(broken, 0), [])

        self.assertEqual([(s["id"], s["status"], s["account"], s["since"]) for s in snap["live"]],
                         [("live1", "idle", "claude", 1.0)])
        self.assertEqual(snap["live"][0]["name"], "Live title")
        recent = {s["id"]: s for s in snap["recent"]}
        self.assertEqual(set(recent), {"old1", "titled", "oc1", "inrepo", "renamed"})
        self.assertEqual(recent["renamed"]["project"], str(repo))
        self.assertEqual(sorted((a["running"], a["description"] or "") for a in snap["live"][0]["agents"]),
                         [(False, ""), (True, "find X")])
        self.assertEqual(recent["inrepo"]["project"], str(repo))
        self.assertEqual(recent["old1"]["project"], "/w")
        self.assertEqual([a["description"] for a in recent["oc1"]["agents"]], ["sub"])
        self.assertEqual(recent["old1"]["name"], "fix the bug")
        self.assertEqual(recent["titled"]["name"], "New title")
        self.assertEqual(recent["oc1"]["name"], "v2 title")
        self.assertEqual(recent["old1"]["cwd"], "/w")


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


if __name__ == "__main__":
    unittest.main()
