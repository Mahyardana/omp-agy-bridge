#!/usr/bin/env python3
"""Self-contained unit and MCP integration tests for session-bridge."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from session_bridge import bridge  # noqa: E402


class BridgeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.omp_agent = self.root / "omp_agent"
        self.omp_sessions = self.omp_agent / "sessions"
        self.agy_data = self.root / "agy_data"
        self.agy_brain = self.agy_data / "brain"
        self.bridge_data = self.root / "bridge_data"
        self.workspace = self.root / "demo-project"

        for d in (self.omp_sessions, self.agy_brain, self.bridge_data, self.workspace):
            d.mkdir(parents=True, exist_ok=True)

        # Configure mock OMP config.yml
        (self.omp_agent / "config.yml").write_text(
            "setupVersion: 3\nmodelRoles:\n  default: openai/gpt-5.4:high\n",
            encoding="utf-8",
        )

        # Patch bridge module paths for isolated testing
        self._orig_paths = (
            bridge.OMP_AGENT_DIR,
            bridge.OMP_SESSIONS_DIR,
            bridge.AGY_DATA_DIR,
            bridge.AGY_SUMMARY_DB,
            bridge.AGY_BRAIN_DIR,
            bridge.BRIDGE_DATA_DIR,
            bridge.EXPORTS_DIR,
        )
        bridge.OMP_AGENT_DIR = self.omp_agent
        bridge.OMP_SESSIONS_DIR = self.omp_sessions
        bridge.AGY_DATA_DIR = self.agy_data
        bridge.AGY_SUMMARY_DB = self.agy_data / "conversation_summaries.db"
        bridge.AGY_BRAIN_DIR = self.agy_brain
        bridge.BRIDGE_DATA_DIR = self.bridge_data
        bridge.EXPORTS_DIR = self.bridge_data / "exports"

        self._seed_fixtures()

    def tearDown(self) -> None:
        (
            bridge.OMP_AGENT_DIR,
            bridge.OMP_SESSIONS_DIR,
            bridge.AGY_DATA_DIR,
            bridge.AGY_SUMMARY_DB,
            bridge.AGY_BRAIN_DIR,
            bridge.BRIDGE_DATA_DIR,
            bridge.EXPORTS_DIR,
        ) = self._orig_paths
        self.tmp.cleanup()

    def _seed_fixtures(self) -> None:
        # 1. Seed a realistic OMP v3 session with compaction, branch, toolCall, toolResult, context_edit
        omp_dir = self.omp_sessions / bridge.encode_omp_session_dir_name(str(self.workspace))
        omp_dir.mkdir(parents=True, exist_ok=True)
        self.omp_id = "01999999-aaaa-7bbb-cccc-111111111111"
        omp_file = omp_dir / f"2026-11-30T10-00-00-000Z_{self.omp_id}.jsonl"
        omp_lines = [
            {"type": "title", "v": 1, "title": "Refactor auth middleware", "source": "auto", "updatedAt": "2026-11-30T10:05:00.000Z", "pad": " " * 32},
            {"type": "session", "version": 3, "id": self.omp_id, "timestamp": "2026-11-30T10:00:00.000Z", "cwd": str(self.workspace)},
            {"type": "model_change", "id": "aaaa0001", "parentId": None, "timestamp": "2026-11-30T10:00:01.000Z", "model": "openai/gpt-5.4"},
            {"type": "message", "id": "aaaa0002", "parentId": "aaaa0001", "timestamp": "2026-11-30T10:00:02.000Z",
             "message": {"role": "user", "content": [{"type": "text", "text": "Old pre-compaction message"}], "timestamp": 1700000002000}},
            # Dead side branch that should NOT be included
            {"type": "message", "id": "dead0001", "parentId": "aaaa0002", "timestamp": "2026-11-30T10:00:03.000Z",
             "message": {"role": "user", "content": [{"type": "text", "text": "Abandoned fork branch"}], "timestamp": 1700000003000}},
            {"type": "compaction", "id": "aaaa0003", "parentId": "aaaa0002", "timestamp": "2026-11-30T10:01:00.000Z",
             "summary": "## Goal\nRefactor JWT validation middleware in src/auth.py.", "firstKeptEntryId": "aaaa0004"},
            {"type": "message", "id": "aaaa0004", "parentId": "aaaa0003", "timestamp": "2026-11-30T10:02:00.000Z",
             "message": {"role": "user", "content": [{"type": "text", "text": "Now add unit tests for token expiry."}], "timestamp": 1700000120000}},
            {"type": "message", "id": "aaaa0005", "parentId": "aaaa0004", "timestamp": "2026-11-30T10:02:10.000Z",
             "message": {"role": "assistant", "provider": "openai", "model": "gpt-5.4",
                         "content": [
                             {"type": "thinking", "thinking": "I should inspect src/auth.py first."},
                             {"type": "toolCall", "id": "call_read_1", "name": "read", "arguments": {"path": "src/auth.py"}},
                         ], "stopReason": "toolUse", "timestamp": 1700000130000}},
            {"type": "message", "id": "aaaa0006", "parentId": "aaaa0005", "timestamp": "2026-11-30T10:02:11.000Z",
             "message": {"role": "toolResult", "toolCallId": "call_read_1", "toolName": "read",
                         "content": [{"type": "text", "text": "def verify_token(tok): ..."}], "isError": False, "timestamp": 1700000131000}},
            {"type": "message", "id": "aaaa0007", "parentId": "aaaa0006", "timestamp": "2026-11-30T10:02:20.000Z",
             "message": {"role": "assistant", "provider": "openai", "model": "gpt-5.4",
                         "content": [{"type": "text", "text": "Added expiry tests in tests/test_auth.py and all tests pass."}],
                         "stopReason": "stop", "timestamp": 1700000140000}},
        ]
        omp_file.write_text("\n".join(json.dumps(x) for x in omp_lines) + "\n", encoding="utf-8")

        # 2. Seed a realistic AGY conversation DB + transcript_full.jsonl
        self.agy_id = "22222222-bbbb-4ccc-dddd-333333333333"
        con = sqlite3.connect(bridge.AGY_SUMMARY_DB)
        con.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id text PRIMARY KEY,
                title text,
                preview text,
                step_count integer,
                last_modified_time text,
                workspace_uris text,
                status text,
                project_id text,
                parent_conversation_id text
            )
            """
        )
        con.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                self.agy_id,
                "Build REST Health Endpoint",
                "Add /healthz endpoint",
                6,
                "2026-11-30 12:00:00+00:00",
                json.dumps([f"file://{self.workspace}"]),
                "CASCADE_RUN_STATUS_IDLE",
                "default-cli-project",
                "",
            ),
        )
        con.commit()
        con.close()

        logs_dir = self.agy_brain / self.agy_id / ".system_generated" / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        agy_steps = [
            {
                "step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
                "created_at": "2026-11-30T11:55:00Z",
                "content": "<USER_REQUEST>\nAdd a /healthz endpoint to app.py\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nTime\n</ADDITIONAL_METADATA>",
            },
            {
                "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "created_at": "2026-11-30T11:55:05Z", "model": "gemini-4-neon-high",
                "thinking": "Let's read app.py and check existing routes.",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": json.dumps(str(self.workspace / "app.py"))}},
                    {"name": "run_command", "args": {"CommandLine": json.dumps("pytest -q"), "WaitMsBeforeAsync": "5000"}},
                ],
            },
            {
                "step_index": 2, "source": "MODEL", "type": "GENERIC", "status": "DONE",
                "created_at": "2026-11-30T11:55:06Z",
                "content": "Created At: 2026-11-30T11:55:06Z\nCompleted At: 2026-11-30T11:55:06Z\napp = FastAPI()",
            },
            {
                "step_index": 3, "source": "MODEL", "type": "GENERIC", "status": "DONE",
                "created_at": "2026-11-30T11:55:08Z",
                "content": "Created At: 2026-11-30T11:55:08Z\nCompleted At: 2026-11-30T11:55:08Z\nCommand exited with code 0.\n\n3 passed",
            },
            {
                "step_index": 4, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "status": "DONE",
                "created_at": "2026-11-30T11:55:09Z",
                "content": "<SYSTEM_MESSAGE>Reminder: work efficiently.</SYSTEM_MESSAGE>",
            },
            {
                "step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "created_at": "2026-11-30T11:55:12Z", "model": "gemini-4-neon-high",
                "content": "Implemented `/healthz` in `app.py` and verified 3 passing tests.",
            },
        ]
        (logs_dir / "transcript_full.jsonl").write_text(
            "\n".join(json.dumps(s) for s in agy_steps) + "\n",
            encoding="utf-8",
        )

    def test_list_and_resolve_sessions(self) -> None:
        omp_list = bridge.list_omp_sessions()
        agy_list = bridge.list_agy_sessions()
        self.assertEqual(len(omp_list), 1)
        self.assertEqual(omp_list[0].id, self.omp_id)
        self.assertEqual(len(agy_list), 1)
        self.assertEqual(agy_list[0].id, self.agy_id)

        self.assertEqual(bridge.resolve_session("omp", "latest").id, self.omp_id)
        self.assertEqual(bridge.resolve_session("omp", "01999999").id, self.omp_id)
        self.assertEqual(bridge.resolve_session("agy", "health").id, self.agy_id)

    def test_parse_omp_respects_branch_and_compaction(self) -> None:
        sinfo = bridge.resolve_session("omp", self.omp_id)
        parsed = bridge.parse_omp_session(sinfo, respect_compaction=True)
        self.assertTrue(parsed.was_compacted)
        all_text = "\n".join(m.text for m in parsed.messages)
        self.assertIn("Refactor JWT validation middleware", all_text)
        self.assertIn("unit tests for token expiry", all_text)
        self.assertNotIn("Abandoned fork branch", all_text)
        self.assertNotIn("Old pre-compaction message", all_text)
        self.assertIn("src/auth.py", parsed.files_touched)

    def test_export_agy_to_omp_full_and_compact(self) -> None:
        res = bridge.export_agy_to_omp(self.agy_id, mode="full")
        out_path = Path(res["omp_session_path"])
        self.assertTrue(out_path.is_file())

        entries = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(entries[0]["type"], "title")
        self.assertEqual(entries[1]["type"], "session")
        self.assertEqual(entries[1]["version"], 3)

        # Verify model_change restores detected default OMP model (openai/gpt-5.4)
        model_changes = [e for e in entries if e.get("type") == "model_change"]
        self.assertGreaterEqual(len(model_changes), 2)
        self.assertEqual(model_changes[-1]["model"], "openai/gpt-5.4")

        # Verify strict parentId chain and 1:1 toolCall/toolResult pairing
        prev_id = None
        pending: list[str] = []
        mapped_tool_names: list[str] = []
        for e in entries[2:]:
            self.assertEqual(e["parentId"], prev_id)
            prev_id = e["id"]
            if e["type"] == "message":
                m = e["message"]
                if m["role"] == "assistant":
                    self.assertEqual(pending, [])
                    for b in m["content"]:
                        if b["type"] == "toolCall":
                            pending.append(b["id"])
                            mapped_tool_names.append(b["name"])
                elif m["role"] == "toolResult":
                    self.assertIn(m["toolCallId"], pending)
                    pending.remove(m["toolCallId"])
        self.assertEqual(pending, [])
        self.assertEqual(mapped_tool_names, ["read", "bash"])

        # Also test compact mode
        compact = bridge.export_agy_to_omp(self.agy_id, mode="compact")
        self.assertTrue(Path(compact["omp_session_path"]).is_file())
        self.assertGreaterEqual(compact["messages_written"], 2)

    def test_export_omp_to_agy_handoff(self) -> None:
        res = bridge.export_omp_to_agy(self.omp_id, create_conversation=False, max_chars=8000)
        self.assertTrue(Path(res["archive_path"]).is_file())
        self.assertTrue(Path(res["handoff_path"]).is_file())
        handoff = Path(res["handoff_path"]).read_text(encoding="utf-8")
        self.assertIn("Refactor auth middleware", handoff)
        self.assertIn("src/auth.py", handoff)
        self.assertIn("agy -i", res["launch_command"])

    def test_mcp_stdio_server_e2e(self) -> None:
        env = os.environ.copy()
        env["PI_CODING_AGENT_DIR"] = str(self.omp_agent)
        env["AGY_DATA_DIR"] = str(self.agy_data)
        env["SESSION_BRIDGE_DATA_DIR"] = str(self.bridge_data)
        env["PYTHONPATH"] = str(REPO_ROOT / "src")

        proc = subprocess.Popen(
            [sys.executable, "-m", "session_bridge.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_sessions", "arguments": {"source": "all"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "import_omp_session", "arguments": {"session": self.omp_id}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "export_agy_to_omp", "arguments": {"session": self.agy_id, "mode": "full"}}},
        ]
        out, err = proc.communicate("\n".join(json.dumps(r) for r in reqs) + "\n", timeout=15)
        self.assertEqual(proc.returncode, 0, msg=f"stderr: {err}")
        resps = [json.loads(line) for line in out.splitlines() if line.strip()]
        self.assertEqual(len(resps), 5)
        self.assertEqual(resps[0]["result"]["serverInfo"]["name"], "session-bridge")
        self.assertEqual(len(resps[1]["result"]["tools"]), 11)
        for r in resps[2:]:
            self.assertFalse(r["result"]["isError"], msg=r)

    def test_opencode_v2_roundtrip(self) -> None:
        # 1. Export OMP -> OpenCode v2 JSON (file_only=True for isolated unit test)
        res = bridge.export_omp_to_opencode(session_selector=self.omp_id, file_only=True)
        self.assertEqual(res["status"], "ok")
        self.assertTrue(Path(res["export_json_path"]).is_file())
        payload = json.loads(Path(res["export_json_path"]).read_text(encoding="utf-8"))
        self.assertIn("cost", payload["info"])
        self.assertIn("tokens", payload["info"])
        self.assertEqual(payload["info"]["location"]["directory"], str(self.workspace))
        types = [m["type"] for m in payload["messages"]]
        self.assertIn("compaction", types)
        self.assertIn("user", types)
        self.assertIn("assistant", types)
        self.assertEqual(types[-1], "idle")
        # Ensure local tool parts are NOT marked executed=True (providerExecuted breaks OpenAI Chat)
        for m in payload["messages"]:
            if m["type"] == "assistant":
                for part in m.get("content") or []:
                    if part.get("type") == "tool":
                        self.assertFalse(part.get("executed", False))

        # 2. Seed a synthetic OpenCode v2 SQLite DB from that payload and round-trip OpenCode -> OMP
        oc_dir = Path(self.tmp.name) / "opencode_data"
        oc_dir.mkdir(parents=True, exist_ok=True)
        oc_db = oc_dir / "opencode.db"
        orig_oc_dir, orig_oc_db = bridge.OPENCODE_DATA_DIR, bridge.OPENCODE_DB
        bridge.OPENCODE_DATA_DIR, bridge.OPENCODE_DB = oc_dir, oc_db
        try:
            con = sqlite3.connect(oc_db)
            con.execute(
                """CREATE TABLE session_v2 (
                    id TEXT PRIMARY KEY, project_id TEXT, parent_id TEXT, title TEXT,
                    directory TEXT, time_created INTEGER, time_updated INTEGER,
                    idle_outcome TEXT, time_archived INTEGER
                )"""
            )
            con.execute(
                """CREATE TABLE session_message (
                    id TEXT PRIMARY KEY, session_id TEXT, type TEXT, seq INTEGER,
                    time_created INTEGER, time_updated INTEGER, data TEXT
                )"""
            )
            con.execute(
                """CREATE TABLE session_part (
                    message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, data TEXT
                )"""
            )
            info = payload["info"]
            con.execute(
                "INSERT INTO session_v2 VALUES (?,?,?,?,?,?,?,?,?)",
                (info["id"], "proj_test", None, info["title"], info["location"]["directory"],
                 info["time"]["created"], info["time"]["updated"], "succeeded", None),
            )
            for seq, m in enumerate(payload["messages"]):
                con.execute(
                    "INSERT INTO session_message VALUES (?,?,?,?,?,?,?)",
                    (m["id"], info["id"], m["type"], seq, m["time"]["created"], m["time"]["created"], json.dumps(m)),
                )
            con.commit()
            con.close()

            oc_list = bridge.list_opencode_sessions()
            self.assertEqual(len(oc_list), 1)
            self.assertEqual(oc_list[0].id, info["id"])

            parsed_oc = bridge.parse_opencode_session(oc_list[0], respect_compaction=True)
            self.assertTrue(parsed_oc.was_compacted)
            self.assertTrue(any(m.role == "assistant" and m.tool_calls for m in parsed_oc.messages))

            back_omp = bridge.export_opencode_to_omp(session_selector=info["id"], mode="full")
            self.assertEqual(back_omp["status"], "ok")
            self.assertTrue(Path(back_omp["omp_session_path"]).is_file())
            self.assertGreaterEqual(back_omp["messages_written"], 3)
        finally:
            bridge.OPENCODE_DATA_DIR, bridge.OPENCODE_DB = orig_oc_dir, orig_oc_db


if __name__ == "__main__":
    unittest.main()
