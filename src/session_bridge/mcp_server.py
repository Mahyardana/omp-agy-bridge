#!/usr/bin/env python3
"""
MCP stdio server for session-bridge.

Works with Antigravity CLI (`agy`), oh-my-pi (`omp`), and OpenCode v2 (`opencode`)
using pure Python 3 standard library (zero external dependencies).
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from typing import Any, Dict, List, Optional

try:
    from . import bridge  # type: ignore[import-not-found]
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import bridge  # noqa: E402


SERVER_INFO = {
    "name": "session-bridge",
    "version": "1.1.0",
}

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "list_sessions",
        "description": (
            "List saved coding agent sessions from oh-my-pi (omp), Antigravity (agy), and/or OpenCode v2 (opencode), "
            "newest first, with session IDs, titles, workspace paths, timestamps, and sizes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "enum": ["all", "omp", "agy", "opencode"],
                    "default": "all",
                    "description": "Which tool's sessions to list.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace path filter (matches sessions in this directory or subdirectories).",
                },
                "query": {
                    "type": "string",
                    "description": "Optional substring filter matching session ID, title, or workspace path.",
                },
                "limit": {
                    "type": "integer",
                    "default": 20,
                    "description": "Maximum number of sessions to return.",
                },
            },
        },
    },
    {
        "name": "import_omp_session",
        "description": (
            "Import an oh-my-pi (omp) session into the CURRENT conversation context (ideal when running inside agy). "
            "Reconstructs the active branch (respecting omp compaction summaries), formats a clean handoff transcript "
            "within the char budget, and archives the complete verbatim transcript on disk for on-demand lookup."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {
                    "type": "string",
                    "default": "latest",
                    "description": "OMP session ID, ID prefix, .jsonl path, title substring, or 'latest'.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace directory to prioritize when resolving 'latest' or ambiguous queries.",
                },
                "max_chars": {
                    "type": "integer",
                    "default": 60000,
                    "description": "Maximum characters to return inline (full verbatim transcript is always saved to disk).",
                },
                "include_tools": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include tool calls and summarized tool outputs.",
                },
                "include_thinking": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include assistant thinking blocks.",
                },
                "respect_compaction": {
                    "type": "boolean",
                    "default": True,
                    "description": "Start from the latest OMP compaction summary if the session was compacted.",
                },
            },
        },
    },
    {
        "name": "import_agy_session",
        "description": (
            "Import an Antigravity (agy) conversation into the CURRENT conversation context (ideal when running inside omp). "
            "Reads the AGY transcript, formats a clean handoff transcript within the char budget, "
            "and archives the complete verbatim transcript on disk."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {
                    "type": "string",
                    "default": "latest",
                    "description": "AGY conversation ID, ID prefix, title substring, or 'latest'.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace directory to prioritize when resolving 'latest'.",
                },
                "max_chars": {
                    "type": "integer",
                    "default": 60000,
                    "description": "Maximum characters to return inline.",
                },
                "include_tools": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include tool calls and summarized tool outputs.",
                },
                "include_thinking": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include assistant thinking blocks.",
                },
            },
        },
    },
    {
        "name": "export_agy_to_omp",
        "description": (
            "Convert an Antigravity (agy) conversation into a NATIVE resumable oh-my-pi (omp) v3 .jsonl session file "
            "under ~/.omp/agent/sessions/<encoded-cwd>/ so you can immediately resume it with `omp -r <id>` or `omp -c`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {
                    "type": "string",
                    "default": "latest",
                    "description": "AGY conversation ID, ID prefix, title substring, 'current', or 'latest'.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace filter for resolving the source AGY session.",
                },
                "target_cwd": {
                    "type": "string",
                    "description": "Optional override for the target OMP session's workspace directory.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["full", "compact", "conversation"],
                    "default": "full",
                    "description": (
                        "'full' preserves native paired toolCall/toolResult messages; "
                        "'compact' merges tool actions into compact notes inside assistant turns; "
                        "'conversation' keeps user & assistant text only."
                    ),
                },
                "include_thinking": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include assistant thinking blocks in 'full' mode.",
                },
                "title": {
                    "type": "string",
                    "description": "Optional custom title for the created OMP session.",
                },
            },
        },
    },
    {
        "name": "export_omp_to_agy",
        "description": (
            "Export an oh-my-pi (omp) session into Antigravity (agy). Saves a full verbatim transcript archive and handoff "
            "file, and optionally creates a new saved AGY conversation immediately resumable via `agy -r <id>`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {
                    "type": "string",
                    "default": "latest",
                    "description": "OMP session ID, ID prefix, .jsonl path, title substring, or 'latest'.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace filter when resolving the source OMP session.",
                },
                "max_chars": {
                    "type": "integer",
                    "default": 60000,
                    "description": "Character budget for the handoff seed prompt.",
                },
                "include_tools": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include tool calls and summarized tool outputs.",
                },
                "include_thinking": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include assistant thinking blocks.",
                },
                "create_conversation": {
                    "type": "boolean",
                    "default": True,
                    "description": (
                        "If true, creates a new saved AGY conversation (via ConversationService API or `agy -p`). "
                        "If false, only generates the handoff file and returns a ready-to-run `agy -i` launch command."
                    ),
                },
                "model": {
                    "type": "string",
                    "description": "Optional AGY model override when creating a conversation.",
                },
            },
        },
    },
    {
        "name": "import_opencode_session",
        "description": (
            "Import an OpenCode v2 session into the CURRENT conversation context (ideal inside agy or omp). "
            "Reads opencode.db (respecting compaction summaries), formats a budget-aware handoff transcript, "
            "and archives the complete verbatim transcript on disk."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {"type": "string", "default": "latest", "description": "OpenCode session ID, prefix, title substring, or 'latest'."},
                "cwd": {"type": "string", "description": "Optional workspace directory filter."},
                "max_chars": {"type": "integer", "default": 60000},
                "include_tools": {"type": "boolean", "default": True},
                "include_thinking": {"type": "boolean", "default": False},
                "respect_compaction": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "export_omp_to_opencode",
        "description": (
            "Convert an oh-my-pi (omp) session into native OpenCode v2 format and import it via `opencode session import` "
            "so you can immediately resume it with `opencode -s <id>`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {"type": "string", "default": "latest", "description": "OMP session ID, prefix, .jsonl path, title substring, or 'latest'."},
                "cwd": {"type": "string", "description": "Optional workspace filter for resolving source OMP session."},
                "target_cwd": {"type": "string", "description": "Optional override for target OpenCode project directory."},
                "mode": {"type": "string", "enum": ["full", "compact", "conversation"], "default": "full"},
                "include_thinking": {"type": "boolean", "default": True},
                "respect_compaction": {"type": "boolean", "default": True},
                "title": {"type": "string"},
                "model": {"type": "string", "description": "Optional OpenCode provider/model override."},
            },
        },
    },
    {
        "name": "export_agy_to_opencode",
        "description": (
            "Convert an Antigravity (agy) conversation into native OpenCode v2 format and import it via `opencode session import`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {"type": "string", "default": "latest", "description": "AGY conversation ID, prefix, title substring, 'current', or 'latest'."},
                "cwd": {"type": "string"},
                "target_cwd": {"type": "string"},
                "mode": {"type": "string", "enum": ["full", "compact", "conversation"], "default": "full"},
                "include_thinking": {"type": "boolean", "default": True},
                "title": {"type": "string"},
                "model": {"type": "string"},
            },
        },
    },
    {
        "name": "export_opencode_to_omp",
        "description": (
            "Convert an OpenCode v2 session into a NATIVE resumable oh-my-pi (omp) v3 .jsonl session file "
            "under ~/.omp/agent/sessions/<encoded-cwd>/ so you can immediately resume it with `omp -r <id>`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {"type": "string", "default": "latest"},
                "cwd": {"type": "string"},
                "target_cwd": {"type": "string"},
                "mode": {"type": "string", "enum": ["full", "compact", "conversation"], "default": "full"},
                "include_thinking": {"type": "boolean", "default": True},
                "respect_compaction": {"type": "boolean", "default": True},
                "title": {"type": "string"},
            },
        },
    },
    {
        "name": "export_opencode_to_agy",
        "description": (
            "Export an OpenCode v2 session into Antigravity (agy), saving a full verbatim archive + handoff file "
            "and optionally creating a saved AGY conversation resumable via `agy -r <id>`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session": {"type": "string", "default": "latest"},
                "cwd": {"type": "string"},
                "max_chars": {"type": "integer", "default": 60000},
                "include_tools": {"type": "boolean", "default": True},
                "include_thinking": {"type": "boolean", "default": False},
                "respect_compaction": {"type": "boolean", "default": True},
                "create_conversation": {"type": "boolean", "default": True},
                "model": {"type": "string"},
            },
        },
    },
    {
        "name": "read_session_turns",
        "description": (
            "Paginate through any omp, agy, or opencode session message-by-message (useful for inspecting earlier middle turns "
            "of very large sessions without overwhelming context)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["source"],
            "properties": {
                "source": {
                    "type": "string",
                    "enum": ["omp", "agy", "opencode"],
                    "description": "Session source ('omp', 'agy', or 'opencode').",
                },
                "session": {
                    "type": "string",
                    "default": "latest",
                    "description": "Session ID, prefix, path, title substring, or 'latest'.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace filter.",
                },
                "start_turn": {
                    "type": "integer",
                    "default": 0,
                    "description": "Zero-based message index to start reading from.",
                },
                "limit": {
                    "type": "integer",
                    "default": 15,
                    "description": "Number of messages to return.",
                },
                "include_tools": {
                    "type": "boolean",
                    "default": True,
                },
                "include_thinking": {
                    "type": "boolean",
                    "default": False,
                },
                "respect_compaction": {
                    "type": "boolean",
                    "default": True,
                },
            },
        },
    },
]


def handle_tool_call(name: str, args: Dict[str, Any]) -> Dict[str, Any]:
    if name == "list_sessions":
        source = args.get("source", "all")
        cwd = args.get("cwd")
        query = args.get("query")
        limit = int(args.get("limit", 20))
        items = []
        if source in ("all", "omp"):
            items.extend(bridge.list_omp_sessions(cwd=cwd, query=query, limit=limit))
        if source in ("all", "agy"):
            items.extend(bridge.list_agy_sessions(cwd=cwd, query=query, limit=limit))
        if source in ("all", "opencode"):
            items.extend(bridge.list_opencode_sessions(cwd=cwd, query=query, limit=limit))
        items.sort(key=lambda s: s.updated_at, reverse=True)
        items = items[:limit]
        return {
            "content": [{"type": "text", "text": json.dumps([s.to_dict() for s in items], indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    if name == "import_omp_session":
        sinfo = bridge.resolve_session("omp", args.get("session", "latest"), cwd=args.get("cwd"))
        parsed = bridge.parse_omp_session(
            sinfo,
            respect_compaction=bool(args.get("respect_compaction", True)),
        )
        handoff, archive_path = bridge.format_session_handoff(
            parsed,
            max_chars=int(args.get("max_chars", 60000)),
            include_tools=bool(args.get("include_tools", True)),
            include_thinking=bool(args.get("include_thinking", False)),
            for_new_conversation=False,
        )
        return {
            "content": [{"type": "text", "text": handoff}],
            "isError": False,
        }

    if name == "import_agy_session":
        sinfo = bridge.resolve_session("agy", args.get("session", "latest"), cwd=args.get("cwd"))
        parsed = bridge.parse_agy_session(sinfo)
        handoff, archive_path = bridge.format_session_handoff(
            parsed,
            max_chars=int(args.get("max_chars", 60000)),
            include_tools=bool(args.get("include_tools", True)),
            include_thinking=bool(args.get("include_thinking", False)),
            for_new_conversation=False,
        )
        return {
            "content": [{"type": "text", "text": handoff}],
            "isError": False,
        }

    if name == "export_agy_to_omp":
        res = bridge.export_agy_to_omp(
            session_selector=args.get("session", "latest"),
            cwd=args.get("cwd"),
            target_cwd=args.get("target_cwd"),
            mode=args.get("mode", "full"),
            include_thinking=bool(args.get("include_thinking", True)),
            title_override=args.get("title"),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    if name == "export_omp_to_agy":
        res = bridge.export_omp_to_agy(
            session_selector=args.get("session", "latest"),
            cwd=args.get("cwd"),
            max_chars=int(args.get("max_chars", 60000)),
            include_tools=bool(args.get("include_tools", True)),
            include_thinking=bool(args.get("include_thinking", False)),
            create_conversation=bool(args.get("create_conversation", True)),
            model=args.get("model"),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    if name == "import_opencode_session":
        sinfo = bridge.resolve_session("opencode", args.get("session", "latest"), cwd=args.get("cwd"))
        parsed = bridge.parse_opencode_session(
            sinfo,
            respect_compaction=bool(args.get("respect_compaction", True)),
        )
        handoff, archive_path = bridge.format_session_handoff(
            parsed,
            max_chars=int(args.get("max_chars", 60000)),
            include_tools=bool(args.get("include_tools", True)),
            include_thinking=bool(args.get("include_thinking", False)),
            for_new_conversation=False,
        )
        return {
            "content": [{"type": "text", "text": handoff}],
            "isError": False,
        }

    if name == "export_omp_to_opencode":
        res = bridge.export_omp_to_opencode(
            session_selector=args.get("session", "latest"),
            cwd=args.get("cwd"),
            target_cwd=args.get("target_cwd"),
            mode=args.get("mode", "full"),
            include_thinking=bool(args.get("include_thinking", True)),
            respect_compaction=bool(args.get("respect_compaction", True)),
            title_override=args.get("title"),
            opencode_model=args.get("model"),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    if name == "export_agy_to_opencode":
        res = bridge.export_agy_to_opencode(
            session_selector=args.get("session", "latest"),
            cwd=args.get("cwd"),
            target_cwd=args.get("target_cwd"),
            mode=args.get("mode", "full"),
            include_thinking=bool(args.get("include_thinking", True)),
            title_override=args.get("title"),
            opencode_model=args.get("model"),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    if name == "export_opencode_to_omp":
        res = bridge.export_opencode_to_omp(
            session_selector=args.get("session", "latest"),
            cwd=args.get("cwd"),
            target_cwd=args.get("target_cwd"),
            mode=args.get("mode", "full"),
            include_thinking=bool(args.get("include_thinking", True)),
            respect_compaction=bool(args.get("respect_compaction", True)),
            title_override=args.get("title"),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    if name == "export_opencode_to_agy":
        res = bridge.export_opencode_to_agy(
            session_selector=args.get("session", "latest"),
            cwd=args.get("cwd"),
            max_chars=int(args.get("max_chars", 60000)),
            include_tools=bool(args.get("include_tools", True)),
            include_thinking=bool(args.get("include_thinking", False)),
            create_conversation=bool(args.get("create_conversation", True)),
            model=args.get("model"),
            respect_compaction=bool(args.get("respect_compaction", True)),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    if name == "read_session_turns":
        res = bridge.read_session_turns(
            source=args["source"],
            session_selector=args.get("session", "latest"),
            cwd=args.get("cwd"),
            start_turn=int(args.get("start_turn", 0)),
            limit=int(args.get("limit", 15)),
            include_tools=bool(args.get("include_tools", True)),
            include_thinking=bool(args.get("include_thinking", False)),
            respect_compaction=bool(args.get("respect_compaction", True)),
        )
        return {
            "content": [{"type": "text", "text": json.dumps(res, indent=2, ensure_ascii=False)}],
            "isError": False,
        }

    raise ValueError(f"Unknown tool: {name}")


class MCPStdioServer:
    def __init__(self) -> None:
        self.use_content_length = False

    def read_message(self) -> Optional[Dict[str, Any]]:
        stdin = sys.stdin.buffer
        while True:
            line = stdin.readline()
            if not line:
                return None
            stripped = line.strip()
            if not stripped:
                continue
            # Support Content-Length framing if a client sends it
            if stripped.lower().startswith(b"content-length:"):
                self.use_content_length = True
                length = int(stripped.split(b":", 1)[1].strip())
                # Read remaining headers until blank line
                while True:
                    hdr = stdin.readline()
                    if not hdr or hdr.strip() == b"":
                        break
                body = stdin.read(length)
                if not body:
                    return None
                return json.loads(body.decode("utf-8"))
            # Default MCP stdio: newline-delimited JSON
            return json.loads(stripped.decode("utf-8"))

    def write_message(self, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        stdout = sys.stdout.buffer
        if self.use_content_length:
            header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
            stdout.write(header + raw)
        else:
            stdout.write(raw + b"\n")
        stdout.flush()

    def run(self) -> None:
        while True:
            try:
                msg = self.read_message()
            except Exception as exc:
                sys.stderr.write(f"[session-bridge] read error: {exc}\n")
                sys.stderr.flush()
                continue
            if msg is None:
                break

            req_id = msg.get("id")
            method = msg.get("method", "")
            params = msg.get("params") or {}

            # Notifications have no id -> do not send a response
            if req_id is None:
                continue

            try:
                if method == "initialize":
                    proto = params.get("protocolVersion") or "2025-03-26"
                    result = {
                        "protocolVersion": proto,
                        "capabilities": {
                            "tools": {"listChanged": False},
                        },
                        "serverInfo": SERVER_INFO,
                    }
                    self.write_message({"jsonrpc": "2.0", "id": req_id, "result": result})

                elif method == "ping":
                    self.write_message({"jsonrpc": "2.0", "id": req_id, "result": {}})

                elif method == "tools/list":
                    self.write_message({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})

                elif method == "tools/call":
                    tool_name = params.get("name", "")
                    tool_args = params.get("arguments") or {}
                    try:
                        tool_res = handle_tool_call(tool_name, tool_args)
                    except Exception as exc:
                        tool_res = {
                            "content": [{"type": "text", "text": f"Error running {tool_name}: {exc}"}],
                            "isError": True,
                        }
                    self.write_message({"jsonrpc": "2.0", "id": req_id, "result": tool_res})

                else:
                    self.write_message({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    })
            except Exception as exc:
                sys.stderr.write(f"[session-bridge] error handling {method}: {traceback.format_exc()}\n")
                sys.stderr.flush()
                self.write_message({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32603, "message": str(exc)},
                })


def main() -> int:
    MCPStdioServer().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
