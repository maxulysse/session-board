import json
import os
import sqlite3
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import session_board as sb


def jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


class SnapshotTest(unittest.TestCase):
    def test_live_recent_and_opencode(self):
        with TemporaryDirectory() as tmp:
            cfg = Path(tmp) / ".claude"
            (cfg / "sessions").mkdir(parents=True)
            (cfg / "sessions/1.json").write_text(json.dumps(
                {"pid": os.getpid(), "sessionId": "live1", "status": "idle", "cwd": "/w", "statusUpdatedAt": 1000}))
            (cfg / "sessions/2.json").write_text(json.dumps(
                {"pid": 2**22 + 12345, "sessionId": "dead", "status": "idle"}))
            jsonl(cfg / "projects/-w/live1.jsonl", [{"type": "user", "cwd": "/w", "message": {"content": "hi"}}])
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

            snap = sb.snapshot([cfg], days=1, opencode_db=db)

        self.assertEqual([(s["id"], s["status"], s["account"], s["since"]) for s in snap["live"]],
                         [("live1", "idle", "claude", 1.0)])
        recent = {s["id"]: s for s in snap["recent"]}
        self.assertEqual(set(recent), {"old1", "titled", "oc1"})
        self.assertEqual(recent["old1"]["name"], "fix the bug")
        self.assertEqual(recent["titled"]["name"], "New title")
        self.assertEqual(recent["oc1"]["name"], "v2 title")
        self.assertEqual(recent["old1"]["cwd"], "/w")


if __name__ == "__main__":
    unittest.main()
