#!/usr/bin/env python3
"""
session-bridge: 3-way session importer/exporter across
oh-my-pi (omp), Antigravity CLI (agy), and OpenCode v2 (opencode).

Pure Python 3 standard library — zero external dependencies.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


HOME = Path.home()
OMP_AGENT_DIR = Path(os.environ.get("PI_CODING_AGENT_DIR", str(HOME / ".omp" / "agent")))
OMP_SESSIONS_DIR = OMP_AGENT_DIR / "sessions"
AGY_DATA_DIR = Path(os.environ.get("AGY_DATA_DIR", str(HOME / ".gemini" / "antigravity-cli")))
AGY_SUMMARY_DB = AGY_DATA_DIR / "conversation_summaries.db"
AGY_BRAIN_DIR = AGY_DATA_DIR / "brain"
OPENCODE_DATA_DIR = Path(
    os.environ.get("OPENCODE_DATA_DIR", str(HOME / ".local" / "share" / "opencode"))
)
OPENCODE_DB = OPENCODE_DATA_DIR / "opencode.db"
BRIDGE_DATA_DIR = Path(
    os.environ.get(
        "SESSION_BRIDGE_DATA_DIR",
        os.environ.get("OMP_AGY_BRIDGE_DATA_DIR", str(HOME / ".local" / "share" / "session-bridge")),
    )
)
EXPORTS_DIR = BRIDGE_DATA_DIR / "exports"

# Mapping from AGY tool names to closest OMP built-in tool names
AGY_TO_OMP_TOOL_MAP = {
    "run_command": "bash",
    "read_file": "read",
    "write_file": "write",
    "edit_file": "edit",
    "search_web": "web_search",
}

OMP_TOOL_PARAM_MAP = {
    "bash": {"CommandLine": "command", "toolSummary": "i"},
    "read": {"Path": "path", "StartLine": "offset", "EndLine": "limit"},
    "write": {"Path": "path", "Content": "content"},
    "edit": {"Path": "path", "Target": "old_text", "Replacement": "new_text"},
    "web_search": {"query": "query"},
}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def now_ms() -> int:
    return int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)


def parse_iso_to_ms(ts: Optional[str]) -> int:
    if not ts:
        return now_ms()
    try:
        s = ts.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        # Handle Go nanosecond timestamps like 2026-11-30 13:16:46.799992554+00:00
        s = re.sub(r"(\.\d{6})\d+", r"\1", s)
        parsed = dt.datetime.fromisoformat(s)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return int(parsed.timestamp() * 1000)
    except Exception:
        return now_ms()


def normalize_iso(ts: Optional[str]) -> str:
    if not ts:
        return now_iso()
    try:
        s = ts.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        s = re.sub(r"(\.\d{6})\d+", r"\1", s)
        parsed = dt.datetime.fromisoformat(s)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        parsed = parsed.astimezone(dt.timezone.utc)
        return parsed.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    except Exception:
        return now_iso()


def ms_to_iso(ts_ms: Optional[int]) -> str:
    if not ts_ms:
        return now_iso()
    try:
        return dt.datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=dt.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.%f"
        )[:-3] + "Z"
    except Exception:
        return now_iso()


def short_hex_id() -> str:
    return secrets.token_hex(4)


def _find_opencode_bin() -> str:
    found = shutil.which("opencode")
    if found:
        return found
    for cand in (HOME / ".opencode" / "bin" / "opencode", HOME / ".local" / "bin" / "opencode"):
        if cand.is_file():
            return str(cand)
    raise FileNotFoundError("`opencode` binary not found in PATH, ~/.opencode/bin, or ~/.local/bin")


def _generate_opencode_id(prefix: str, ts_ms: int) -> str:
    """Generate a unique OpenCode-compatible sortable ID like ses_<12hex><14alnum>."""
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    ts_hex = f"{max(0, int(ts_ms)):012x}"[-12:]
    rand_tail = "".join(secrets.choice(alphabet) for _ in range(14))
    return f"{prefix}_{ts_hex}{rand_tail}"


def decode_file_uri(uri: str) -> str:
    if uri.startswith("file://"):
        parsed = urllib.parse.urlparse(uri)
        return urllib.parse.unquote(parsed.path)
    return uri


def safe_json_loads(val: Any) -> Any:
    if not isinstance(val, str):
        return val
    s = val.strip()
    if not s:
        return val
    if (s[0] in '{["' or s in ("true", "false", "null") or re.match(r"^-?\d+(\.\d+)?$", s)):
        try:
            return json.loads(s)
        except Exception:
            return val
    return val


def truncate_text(text: str, max_chars: int, marker: str = "\n...[truncated]...\n") -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= len(marker) + 20:
        return text[:max_chars]
    head = int(max_chars * 0.65)
    tail = max_chars - head - len(marker)
    return text[:head] + marker + text[-tail:]


# =============================================================================
# Canonical Intermediate Representation
# =============================================================================

@dataclass
class ToolCallItem:
    id: str
    name: str
    arguments: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolResultItem:
    tool_call_id: str
    tool_name: str
    content: str
    is_error: bool = False
    media: List[str] = field(default_factory=list)
    timestamp: Optional[str] = None


@dataclass
class CanonicalMessage:
    role: str  # "user" | "assistant" | "toolResult" | "compaction"
    text: str = ""
    thinking: str = ""
    tool_calls: List[ToolCallItem] = field(default_factory=list)
    tool_result: Optional[ToolResultItem] = None
    timestamp: Optional[str] = None
    model: Optional[str] = None
    media: List[str] = field(default_factory=list)


@dataclass
class SessionInfo:
    source: str  # "omp" | "agy"
    id: str
    title: str
    cwd: str
    updated_at: str
    created_at: str
    size_bytes: int
    path: str
    status: str = ""
    turn_count: Optional[int] = None
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "id": self.id,
            "title": self.title,
            "cwd": self.cwd,
            "updated_at": self.updated_at,
            "created_at": self.created_at,
            "size_bytes": self.size_bytes,
            "path": self.path,
            "status": self.status,
            "turn_count": self.turn_count,
            **self.extra,
        }


@dataclass
class ParsedSession:
    info: SessionInfo
    messages: List[CanonicalMessage]
    compaction_summary: str = ""
    models_used: List[str] = field(default_factory=list)
    files_touched: List[str] = field(default_factory=list)
    was_compacted: bool = False


# =============================================================================
# OMP Directory Encoding & Discovery
# =============================================================================

def encode_omp_session_dir_name(cwd: str) -> str:
    """
    Encode a workspace cwd into oh-my-pi's ~/.omp/agent/sessions/<dir> name.
    Matches observed omp v18/v19 conventions:
      /home/<user>        -> "-"
      /home/<user>/foo/bar -> "-foo-bar"
      /tmp                -> "-tmp"
      /tmp/foo            -> "-tmp-foo"
      /other/path         -> "--other-path--"
    """
    norm = os.path.abspath(os.path.expanduser(cwd or os.getcwd()))
    home_str = os.path.abspath(str(HOME))

    if norm == home_str:
        return "-"
    if norm.startswith(home_str + os.sep):
        rel = norm[len(home_str) + 1:]
        safe = re.sub(r"[/\\:]", "-", rel)
        return f"-{safe}"
    if norm == "/tmp" or norm.startswith("/tmp/"):
        safe = re.sub(r"[/\\:]", "-", norm.lstrip("/"))
        return f"-{safe}"
    safe = re.sub(r"[/\\:]", "-", norm.lstrip("/\\"))
    return f"--{safe}--"


def resolve_omp_session_dir(cwd: str) -> Path:
    """
    Find an existing OMP session directory whose header.cwd matches `cwd`,
    otherwise compute the canonical encoded directory name.
    """
    norm = os.path.abspath(os.path.expanduser(cwd or os.getcwd()))
    if OMP_SESSIONS_DIR.is_dir():
        for entry in OMP_SESSIONS_DIR.iterdir():
            if not entry.is_dir():
                continue
            for jf in sorted(entry.glob("*.jsonl"), reverse=True)[:2]:
                hdr = _read_omp_header(jf)
                if hdr.get("cwd") and os.path.abspath(hdr["cwd"]) == norm:
                    return entry
    return OMP_SESSIONS_DIR / encode_omp_session_dir_name(norm)


def _read_omp_header(path: Path) -> Dict[str, Any]:
    """Fast read of just the first few header lines of an OMP .jsonl file."""
    info: Dict[str, Any] = {"title": "", "id": "", "cwd": "", "timestamp": ""}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for _ in range(10):
                line = f.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                t = obj.get("type")
                if t == "title":
                    if obj.get("title"):
                        info["title"] = obj["title"]
                    if obj.get("updatedAt"):
                        info["updated_at"] = obj["updatedAt"]
                elif t == "session":
                    info["id"] = obj.get("id", "")
                    info["cwd"] = obj.get("cwd", "")
                    info["timestamp"] = obj.get("timestamp", "")
                    if not info["title"] and obj.get("title"):
                        info["title"] = obj["title"]
                    break
    except OSError:
        pass

    # Fallback ID from filename: <timestamp>_<uuid>.jsonl
    if not info["id"]:
        stem = path.stem
        if "_" in stem:
            info["id"] = stem.split("_", 1)[1]
        else:
            info["id"] = stem
    return info


def list_omp_sessions(
    cwd: Optional[str] = None,
    query: Optional[str] = None,
    limit: int = 20,
) -> List[SessionInfo]:
    results: List[SessionInfo] = []
    if not OMP_SESSIONS_DIR.is_dir():
        return results

    cwd_norm = os.path.abspath(os.path.expanduser(cwd)) if cwd else None
    q_low = query.lower().strip() if query else None

    for jf in OMP_SESSIONS_DIR.glob("*/*.jsonl"):
        if jf.name.startswith("."):
            continue
        try:
            st = jf.stat()
        except OSError:
            continue
        hdr = _read_omp_header(jf)
        s_cwd = hdr.get("cwd", "")
        s_id = hdr.get("id", jf.stem)
        s_title = hdr.get("title", "") or "(untitled)"
        mtime_iso = dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        created_at = normalize_iso(hdr.get("timestamp")) if hdr.get("timestamp") else mtime_iso

        if cwd_norm:
            if not s_cwd:
                continue
            s_cwd_norm = os.path.abspath(s_cwd)
            if s_cwd_norm != cwd_norm and not s_cwd_norm.startswith(cwd_norm + os.sep):
                continue

        if q_low:
            hay = f"{s_id} {s_title} {s_cwd}".lower()
            if q_low not in hay:
                continue

        results.append(SessionInfo(
            source="omp",
            id=s_id,
            title=s_title,
            cwd=s_cwd,
            updated_at=mtime_iso,
            created_at=created_at,
            size_bytes=st.st_size,
            path=str(jf),
        ))

    results.sort(key=lambda s: s.updated_at, reverse=True)
    return results[:limit] if limit and limit > 0 else results


# =============================================================================
# AGY Discovery
# =============================================================================

def _find_agy_transcript(conv_id: str) -> Tuple[Optional[Path], Optional[Path]]:
    logs_dir = AGY_BRAIN_DIR / conv_id / ".system_generated" / "logs"
    full_p = logs_dir / "transcript_full.jsonl"
    compact_p = logs_dir / "transcript.jsonl"
    return (full_p if full_p.is_file() else None, compact_p if compact_p.is_file() else None)


def list_agy_sessions(
    cwd: Optional[str] = None,
    query: Optional[str] = None,
    limit: int = 20,
) -> List[SessionInfo]:
    results: List[SessionInfo] = []
    seen_ids = set()
    cwd_norm = os.path.abspath(os.path.expanduser(cwd)) if cwd else None
    q_low = query.lower().strip() if query else None

    if AGY_SUMMARY_DB.is_file():
        con = None
        try:
            con = sqlite3.connect(f"file:{AGY_SUMMARY_DB}?mode=ro", uri=True, timeout=3.0)
            rows = con.execute(
                """
                SELECT conversation_id, title, preview, step_count, last_modified_time,
                       workspace_uris, status, project_id, parent_conversation_id
                FROM conversation_summaries
                ORDER BY last_modified_time DESC
                """
            ).fetchall()
            for row in rows:
                cid, title, preview, step_count, mtime, ws_uris_raw, status, proj_id, parent_id = row
                if parent_id:
                    # Skip internal child subagent conversations in default listings
                    continue
                seen_ids.add(cid)
                s_cwd = ""
                try:
                    uris = json.loads(ws_uris_raw) if ws_uris_raw else []
                    if uris:
                        s_cwd = decode_file_uri(uris[0])
                except Exception:
                    pass

                full_p, compact_p = _find_agy_transcript(cid)
                tpath = full_p or compact_p
                size_bytes = tpath.stat().st_size if tpath and tpath.is_file() else 0
                s_title = title or (preview[:80] if preview else "(untitled)")
                norm_mtime = normalize_iso(mtime)

                if cwd_norm:
                    if not s_cwd:
                        continue
                    s_cwd_norm = os.path.abspath(s_cwd)
                    if s_cwd_norm != cwd_norm and not s_cwd_norm.startswith(cwd_norm + os.sep):
                        continue

                if q_low:
                    hay = f"{cid} {s_title} {s_cwd} {preview or ''}".lower()
                    if q_low not in hay:
                        continue

                results.append(SessionInfo(
                    source="agy",
                    id=cid,
                    title=s_title,
                    cwd=s_cwd,
                    updated_at=norm_mtime,
                    created_at=norm_mtime,
                    size_bytes=size_bytes,
                    path=str(tpath) if tpath else str(AGY_BRAIN_DIR / cid),
                    status=(status or "").replace("CASCADE_RUN_STATUS_", "").lower(),
                    turn_count=step_count,
                    extra={"project_id": proj_id or "", "has_transcript": bool(tpath)},
                ))
        except Exception:
            pass
        finally:
            if con:
                con.close()

    # Also catch any brain dirs not yet flushed to conversation_summaries.db
    if AGY_BRAIN_DIR.is_dir():
        for d in AGY_BRAIN_DIR.iterdir():
            if not d.is_dir() or d.name in seen_ids:
                continue
            full_p, compact_p = _find_agy_transcript(d.name)
            tpath = full_p or compact_p
            if not tpath:
                continue
            st = tpath.stat()
            mtime_iso = dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if q_low and q_low not in d.name.lower():
                continue
            if cwd_norm:
                continue
            results.append(SessionInfo(
                source="agy",
                id=d.name,
                title="(untitled)",
                cwd="",
                updated_at=mtime_iso,
                created_at=mtime_iso,
                size_bytes=st.st_size,
                path=str(tpath),
                status="unknown",
                extra={"has_transcript": True},
            ))

    results.sort(key=lambda s: s.updated_at, reverse=True)
    return results[:limit] if limit and limit > 0 else results


def list_opencode_sessions(
    cwd: Optional[str] = None,
    query: Optional[str] = None,
    limit: int = 20,
) -> List[SessionInfo]:
    """List OpenCode v2 sessions from ~/.local/share/opencode/opencode.db (session_v2)."""
    results: List[SessionInfo] = []
    if not OPENCODE_DB.is_file():
        return results

    cwd_norm = os.path.abspath(os.path.expanduser(cwd)) if cwd else None
    q_low = query.lower().strip() if query else None

    con = None
    try:
        con = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=3.0)
        rows = con.execute(
            """
            SELECT s.id, COALESCE(s.title, ''), COALESCE(s.directory, ''),
                   s.time_created, s.time_updated, COALESCE(s.idle_outcome, ''),
                   COALESCE(s.project_id, ''),
                   (SELECT COUNT(*) FROM session_message m WHERE m.session_id = s.id AND m.type = 'user') AS turns,
                   (SELECT COALESCE(SUM(LENGTH(m.data)), 0) FROM session_message m WHERE m.session_id = s.id) AS sz
            FROM session_v2 s
            WHERE s.parent_id IS NULL AND s.time_archived IS NULL
            ORDER BY s.time_updated DESC
            """
        ).fetchall()
        for row in rows:
            sid, title, directory, t_created, t_updated, outcome, proj_id, turns, sz = row
            s_cwd = directory or ""
            s_title = title or "(untitled)"
            upd_iso = ms_to_iso(t_updated)
            cre_iso = ms_to_iso(t_created)

            if cwd_norm:
                if not s_cwd:
                    continue
                s_cwd_norm = os.path.abspath(s_cwd)
                if s_cwd_norm != cwd_norm and not s_cwd_norm.startswith(cwd_norm + os.sep):
                    continue

            if q_low:
                hay = f"{sid} {s_title} {s_cwd}".lower()
                if q_low not in hay:
                    continue

            results.append(SessionInfo(
                source="opencode",
                id=sid,
                title=s_title,
                cwd=s_cwd,
                updated_at=upd_iso,
                created_at=cre_iso,
                size_bytes=int(sz or 0),
                path=str(OPENCODE_DB),
                status=outcome or "idle",
                turn_count=int(turns or 0),
                extra={"project_id": proj_id},
            ))
    except Exception:
        pass
    finally:
        if con:
            con.close()

    results.sort(key=lambda s: s.updated_at, reverse=True)
    return results[:limit] if limit and limit > 0 else results


def resolve_session(source: str, selector: str = "latest", cwd: Optional[str] = None) -> SessionInfo:
    """Resolve a session selector ('latest', file path, ID prefix, or title substring)."""
    if source == "oc":
        source = "opencode"
    if source == "omp":
        p = Path(selector).expanduser()
        if selector != "latest" and p.is_file() and p.suffix == ".jsonl":
            hdr = _read_omp_header(p)
            st = p.stat()
            mtime_iso = dt.datetime.fromtimestamp(st.st_mtime, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return SessionInfo(
                source="omp",
                id=hdr.get("id", p.stem),
                title=hdr.get("title", "") or "(untitled)",
                cwd=hdr.get("cwd", ""),
                updated_at=mtime_iso,
                created_at=normalize_iso(hdr.get("timestamp")) if hdr.get("timestamp") else mtime_iso,
                size_bytes=st.st_size,
                path=str(p.resolve()),
            )
        sessions = list_omp_sessions(cwd=cwd, limit=0)
        if not sessions and cwd:
            sessions = list_omp_sessions(cwd=None, limit=0)
    elif source == "agy":
        sessions = list_agy_sessions(cwd=cwd, limit=0)
        if not sessions and cwd:
            sessions = list_agy_sessions(cwd=None, limit=0)
    elif source == "opencode":
        sessions = list_opencode_sessions(cwd=cwd, limit=0)
        if not sessions and cwd:
            sessions = list_opencode_sessions(cwd=None, limit=0)
    else:
        raise ValueError(f"Unknown source: {source!r}. Expected 'omp', 'agy', or 'opencode'.")

    if not sessions:
        raise FileNotFoundError(f"No {source} sessions found" + (f" for cwd={cwd}" if cwd else ""))

    sel = (selector or "latest").strip()
    if sel.lower() == "latest":
        return sessions[0]
    if sel.lower() == "current" and source == "agy":
        cur_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
        if cur_id:
            for s in sessions:
                if s.id == cur_id:
                    return s

    # 1. Exact ID match
    for s in sessions:
        if s.id == sel:
            return s
    # 2. ID prefix match
    sel_low = sel.lower()
    prefix_matches = [s for s in sessions if s.id.lower().startswith(sel_low)]
    if len(prefix_matches) == 1:
        return prefix_matches[0]
    if len(prefix_matches) > 1:
        return prefix_matches[0]  # newest matching prefix
    # 3. Title / cwd substring match
    sub_matches = [s for s in sessions if sel_low in f"{s.title} {s.cwd}".lower()]
    if sub_matches:
        return sub_matches[0]

    raise FileNotFoundError(f"No {source} session matching {selector!r}")


# =============================================================================
# OMP Session Parser
# =============================================================================

def _extract_files_from_tool(tool_name: str, args: Dict[str, Any]) -> List[str]:
    files: List[str] = []
    if not isinstance(args, dict):
        return files
    for key in ("path", "Path", "file", "file_path", "target", "TargetFile", "DirectoryPath"):
        val = args.get(key)
        if isinstance(val, str) and val.strip():
            files.append(val.strip())
    return files


def parse_omp_session(
    session_info: SessionInfo,
    respect_compaction: bool = True,
) -> ParsedSession:
    """
    Parse an OMP v3 .jsonl session file, reconstructing the active tree branch
    (handling forks, compactions, and context_edits).
    """
    entries_by_id: Dict[str, Dict[str, Any]] = {}
    ordered_entries: List[Dict[str, Any]] = []
    header_title = session_info.title
    header_cwd = session_info.cwd
    models_used: List[str] = []
    last_leaf_id: Optional[str] = None
    context_edits: Dict[str, Any] = {}

    with open(session_info.path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            t = obj.get("type")
            if t == "title" and obj.get("title"):
                header_title = obj["title"]
                continue
            if t == "session":
                if obj.get("cwd"):
                    header_cwd = obj["cwd"]
                if obj.get("title") and (not header_title or header_title == "(untitled)"):
                    header_title = obj["title"]
                continue
            if t == "title_change" and obj.get("title"):
                header_title = obj["title"]

            eid = obj.get("id")
            if eid:
                entries_by_id[eid] = obj
            ordered_entries.append(obj)

            if t == "context_edit" and obj.get("targetId"):
                context_edits[obj["targetId"]] = obj.get("replacement")

            if t in ("message", "compaction", "custom_message") and eid:
                last_leaf_id = eid

    # Walk active branch from leaf back to root
    branch: List[Dict[str, Any]] = []
    if last_leaf_id and last_leaf_id in entries_by_id:
        cur = last_leaf_id
        visited = set()
        while cur and cur in entries_by_id and cur not in visited:
            visited.add(cur)
            entry = entries_by_id[cur]
            branch.append(entry)
            cur = entry.get("parentId")
        branch.reverse()
    else:
        branch = ordered_entries

    # Check for compaction on active branch
    compaction_summary = ""
    was_compacted = False
    if respect_compaction:
        last_comp_idx = -1
        for idx, entry in enumerate(branch):
            if entry.get("type") == "compaction":
                last_comp_idx = idx
        if last_comp_idx >= 0:
            comp_entry = branch[last_comp_idx]
            compaction_summary = comp_entry.get("summary", "") or ""
            was_compacted = True
            first_kept = comp_entry.get("firstKeptEntryId")
            kept_start = last_comp_idx + 1
            if first_kept:
                for idx, entry in enumerate(branch):
                    if entry.get("id") == first_kept:
                        kept_start = min(idx, last_comp_idx + 1)
                        break
            # Keep compaction summary + entries from kept_start onward (excluding older compaction entries)
            branch = [comp_entry] + [
                e for i, e in enumerate(branch)
                if i >= kept_start and i != last_comp_idx
            ]

    messages: List[CanonicalMessage] = []
    files_touched: List[str] = []
    files_seen = set()

    for entry in branch:
        eid = entry.get("id")
        if eid and eid in context_edits:
            rep = context_edits[eid]
            if rep is None:
                continue  # pruned by context_edit

        t = entry.get("type")
        ts = entry.get("timestamp")

        if t == "model_change":
            m = entry.get("model") or f"{entry.get('provider', '')}/{entry.get('modelId', '')}".strip("/")
            if m and m not in models_used:
                models_used.append(m)
            continue

        if t == "compaction":
            summary = entry.get("summary", "")
            if summary:
                messages.append(CanonicalMessage(
                    role="compaction",
                    text=summary,
                    timestamp=ts,
                ))
            continue

        if t == "custom_message":
            content = entry.get("content", "")
            if isinstance(content, list):
                content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
            if content:
                messages.append(CanonicalMessage(
                    role="user",
                    text=str(content),
                    timestamp=ts,
                ))
            continue

        if t != "message":
            continue

        msg = entry.get("message") or {}
        role = msg.get("role")
        if role == "system":
            continue

        if role == "user":
            texts: List[str] = []
            media: List[str] = []
            content = msg.get("content", [])
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    bt = block.get("type")
                    if bt == "text" and block.get("text"):
                        texts.append(block["text"])
                    elif bt == "image":
                        media.append(block.get("mimeType", "image"))
            combined = "\n".join(texts).strip()
            if combined or media:
                messages.append(CanonicalMessage(
                    role="user",
                    text=combined,
                    timestamp=ts,
                    media=media,
                ))

        elif role == "assistant":
            m = msg.get("model")
            prov = msg.get("provider")
            full_m = f"{prov}/{m}" if prov and m else (m or "")
            if full_m and full_m not in models_used:
                models_used.append(full_m)

            texts = []
            thinkings = []
            tool_calls: List[ToolCallItem] = []
            content = msg.get("content", [])
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    bt = block.get("type")
                    if bt == "text" and block.get("text"):
                        texts.append(block["text"])
                    elif bt == "thinking" and block.get("thinking"):
                        thinkings.append(block["thinking"])
                    elif bt == "toolCall":
                        tc_id = block.get("id") or f"call_{short_hex_id()}"
                        tc_name = block.get("name") or "unknown"
                        tc_args = block.get("arguments") or {}
                        if isinstance(tc_args, str):
                            tc_args = safe_json_loads(tc_args)
                        if not isinstance(tc_args, dict):
                            tc_args = {"raw": tc_args}
                        tool_calls.append(ToolCallItem(id=tc_id, name=tc_name, arguments=tc_args))
                        for fp in _extract_files_from_tool(tc_name, tc_args):
                            if fp not in files_seen:
                                files_seen.add(fp)
                                files_touched.append(fp)

            if texts or thinkings or tool_calls:
                messages.append(CanonicalMessage(
                    role="assistant",
                    text="\n".join(texts).strip(),
                    thinking="\n".join(thinkings).strip(),
                    tool_calls=tool_calls,
                    timestamp=ts,
                    model=full_m or None,
                ))

        elif role == "toolResult":
            texts = []
            media = []
            content = msg.get("content", [])
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    bt = block.get("type")
                    if bt == "text" and block.get("text"):
                        texts.append(block["text"])
                    elif bt == "image":
                        media.append(block.get("mimeType", "image"))
            tr = ToolResultItem(
                tool_call_id=msg.get("toolCallId", ""),
                tool_name=msg.get("toolName", "tool"),
                content="\n".join(texts),
                is_error=bool(msg.get("isError", False)),
                media=media,
                timestamp=ts,
            )
            messages.append(CanonicalMessage(
                role="toolResult",
                tool_result=tr,
                timestamp=ts,
            ))

    updated_info = SessionInfo(
        source="omp",
        id=session_info.id,
        title=header_title or session_info.title,
        cwd=header_cwd or session_info.cwd,
        updated_at=session_info.updated_at,
        created_at=session_info.created_at,
        size_bytes=session_info.size_bytes,
        path=session_info.path,
        turn_count=sum(1 for m in messages if m.role == "user"),
    )

    return ParsedSession(
        info=updated_info,
        messages=messages,
        compaction_summary=compaction_summary,
        models_used=models_used,
        files_touched=files_touched,
        was_compacted=was_compacted,
    )


# =============================================================================
# AGY Session Parser
# =============================================================================

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
_AGY_TIMESTAMP_PREFIX_RE = re.compile(
    r"^(?:(?:Created At|Completed At): [^\n]*\n)+",
    re.MULTILINE,
)


def _clean_agy_user_content(raw: str) -> str:
    m = _USER_REQ_RE.search(raw)
    if m:
        return m.group(1).strip()
    # Strip trailing metadata blocks if no <USER_REQUEST> tag
    cleaned = re.sub(r"<ADDITIONAL_METADATA>.*?</ADDITIONAL_METADATA>", "", raw, flags=re.DOTALL)
    cleaned = re.sub(r"<USER_SETTINGS_CHANGE>.*?</USER_SETTINGS_CHANGE>", "", cleaned, flags=re.DOTALL)
    return cleaned.strip()


def _clean_agy_tool_output(raw: str) -> str:
    return _AGY_TIMESTAMP_PREFIX_RE.sub("", raw, count=1).strip()


def parse_agy_session(session_info: SessionInfo) -> ParsedSession:
    """Parse an AGY conversation from transcript_full.jsonl (falling back to transcript.jsonl)."""
    full_p, compact_p = _find_agy_transcript(session_info.id)
    tpath = full_p or compact_p
    if not tpath:
        p = Path(session_info.path)
        if p.is_file():
            tpath = p
        else:
            raise FileNotFoundError(
                f"No transcript file found for AGY conversation {session_info.id} "
                f"(checked {AGY_BRAIN_DIR / session_info.id})"
            )

    steps: List[Dict[str, Any]] = []
    with open(tpath, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                steps.append(json.loads(line))
            except Exception:
                continue

    messages: List[CanonicalMessage] = []
    models_used: List[str] = []
    files_touched: List[str] = []
    files_seen = set()

    pending_calls: List[ToolCallItem] = []

    for step in steps:
        stype = step.get("type", "")
        source = step.get("source", "")
        ts = step.get("created_at")

        if stype == "USER_INPUT":
            # Flush any unmatched tool calls before a new user turn
            pending_calls.clear()
            raw = step.get("content", "")
            text = _clean_agy_user_content(raw)
            if text:
                messages.append(CanonicalMessage(role="user", text=text, timestamp=ts))

        elif stype == "PLANNER_RESPONSE":
            pending_calls.clear()
            model = step.get("model") or ""
            if model and model not in models_used:
                models_used.append(model)

            text = (step.get("content") or "").strip()
            thinking = (step.get("thinking") or "").strip()
            raw_tcs = step.get("tool_calls") or []
            tool_calls: List[ToolCallItem] = []

            for raw_tc in raw_tcs:
                tc_name = raw_tc.get("name") or "unknown"
                raw_args = raw_tc.get("args") or {}
                parsed_args: Dict[str, Any] = {}
                if isinstance(raw_args, dict):
                    for k, v in raw_args.items():
                        parsed_args[k] = safe_json_loads(v)
                tc_id = f"call_{short_hex_id()}"
                tc = ToolCallItem(id=tc_id, name=tc_name, arguments=parsed_args)
                tool_calls.append(tc)
                for fp in _extract_files_from_tool(tc_name, parsed_args):
                    if fp not in files_seen:
                        files_seen.add(fp)
                        files_touched.append(fp)

            if text or thinking or tool_calls:
                messages.append(CanonicalMessage(
                    role="assistant",
                    text=text,
                    thinking=thinking,
                    tool_calls=tool_calls,
                    timestamp=ts,
                    model=model or None,
                ))
                pending_calls = list(tool_calls)

        elif stype == "GENERIC" and source == "MODEL":
            raw_content = step.get("content") or ""
            cleaned = _clean_agy_tool_output(raw_content)
            media_list = []
            for m in step.get("media") or []:
                if isinstance(m, dict):
                    uri = decode_file_uri(m.get("uri", ""))
                    mt = m.get("mime_type", "media")
                    media_list.append(f"{mt}: {uri}" if uri else mt)
            if media_list and not cleaned:
                cleaned = f"[Attached media: {', '.join(media_list)}]"

            if pending_calls:
                matched = pending_calls.pop(0)
                is_err = "Command exited with code " in cleaned and "Command exited with code 0" not in cleaned
                tr = ToolResultItem(
                    tool_call_id=matched.id,
                    tool_name=matched.name,
                    content=cleaned,
                    is_error=is_err,
                    media=media_list,
                    timestamp=ts,
                )
                messages.append(CanonicalMessage(
                    role="toolResult",
                    tool_result=tr,
                    timestamp=ts,
                ))

        elif stype == "SYSTEM_MESSAGE":
            # Skip internal Antigravity nudges/reminders; keep explicit inter-agent messages if substantial
            raw = step.get("content") or ""
            if "[Message]" in raw:
                cleaned = re.sub(r"^.*?<SYSTEM_MESSAGE>\s*", "", raw, flags=re.DOTALL)
                cleaned = re.sub(r"\s*</SYSTEM_MESSAGE>\s*$", "", cleaned, flags=re.DOTALL).strip()
                if cleaned:
                    messages.append(CanonicalMessage(
                        role="user",
                        text=f"[System notification]\n{cleaned}",
                        timestamp=ts,
                    ))

    # Safety: ensure every assistant toolCall has a matching toolResult so strict providers don't reject it
    normalized_messages = _ensure_paired_tool_calls(messages)

    updated_info = SessionInfo(
        source="agy",
        id=session_info.id,
        title=session_info.title,
        cwd=session_info.cwd,
        updated_at=session_info.updated_at,
        created_at=session_info.created_at,
        size_bytes=tpath.stat().st_size if tpath.is_file() else session_info.size_bytes,
        path=str(tpath),
        status=session_info.status,
        turn_count=sum(1 for m in normalized_messages if m.role == "user"),
        extra=session_info.extra,
    )

    return ParsedSession(
        info=updated_info,
        messages=normalized_messages,
        models_used=models_used,
        files_touched=files_touched,
    )


def _ensure_paired_tool_calls(messages: List[CanonicalMessage]) -> List[CanonicalMessage]:
    """Guarantee every assistant toolCall is followed by matching toolResult(s) before next user/assistant turn."""
    out: List[CanonicalMessage] = []
    i = 0
    n = len(messages)
    while i < n:
        msg = messages[i]
        if msg.role == "assistant" and msg.tool_calls:
            out.append(msg)
            expected = {tc.id: tc for tc in msg.tool_calls}
            order = [tc.id for tc in msg.tool_calls]
            found: Dict[str, CanonicalMessage] = {}
            j = i + 1
            while j < n and messages[j].role == "toolResult":
                tr = messages[j].tool_result
                if tr and tr.tool_call_id in expected:
                    found[tr.tool_call_id] = messages[j]
                j += 1
            for cid in order:
                if cid in found:
                    out.append(found[cid])
                else:
                    tc = expected[cid]
                    out.append(CanonicalMessage(
                        role="toolResult",
                        tool_result=ToolResultItem(
                            tool_call_id=cid,
                            tool_name=tc.name,
                            content="(no output recorded in transcript)",
                            is_error=False,
                            timestamp=msg.timestamp,
                        ),
                        timestamp=msg.timestamp,
                    ))
            i = j
        elif msg.role == "toolResult":
            # Orphan toolResult — skip so we don't emit unpaired tool responses
            i += 1
        else:
            out.append(msg)
            i += 1
    return out


# =============================================================================
# OpenCode v2 Session Parser
# =============================================================================

def parse_opencode_session(
    session_info: SessionInfo,
    respect_compaction: bool = True,
) -> ParsedSession:
    """
    Parse an OpenCode v2 session from ~/.local/share/opencode/opencode.db
    (reading both session_message.data.content and session_part rows).
    """
    if not OPENCODE_DB.is_file():
        raise FileNotFoundError(f"OpenCode database not found at {OPENCODE_DB}")

    con = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=3.0)
    try:
        msg_rows = con.execute(
            """
            SELECT id, type, time_created, data
            FROM session_message
            WHERE session_id = ?
            ORDER BY seq ASC, time_created ASC
            """,
            (session_info.id,),
        ).fetchall()
        part_rows = con.execute(
            """
            SELECT message_id, type, data
            FROM session_part
            WHERE session_id = ?
            ORDER BY message_id ASC, ordinal ASC
            """,
            (session_info.id,),
        ).fetchall()
    finally:
        con.close()

    parts_by_msg: Dict[str, List[Dict[str, Any]]] = {}
    for mid, _ptype, pdata_raw in part_rows:
        try:
            parts_by_msg.setdefault(mid, []).append(json.loads(pdata_raw))
        except Exception:
            continue

    parsed_rows: List[Tuple[str, str, int, Dict[str, Any]]] = []
    for mid, mtype, t_created, raw_data in msg_rows:
        try:
            d = json.loads(raw_data)
        except Exception:
            continue
        parsed_rows.append((mid, mtype, int(t_created or 0), d))

    compaction_summary = ""
    was_compacted = False
    if respect_compaction:
        last_comp_idx = -1
        for idx, (_mid, mtype, _tc, d) in enumerate(parsed_rows):
            if mtype == "compaction" and d.get("status") == "completed" and d.get("summary"):
                last_comp_idx = idx
        if last_comp_idx >= 0:
            compaction_summary = parsed_rows[last_comp_idx][3].get("summary", "") or ""
            was_compacted = True
            parsed_rows = parsed_rows[last_comp_idx:]

    messages: List[CanonicalMessage] = []
    models_used: List[str] = []
    files_touched: List[str] = []
    files_seen = set()

    for mid, mtype, t_created, d in parsed_rows:
        ts_iso = ms_to_iso(t_created)
        if mtype == "compaction":
            summary = (d.get("summary") or "").strip()
            if summary:
                messages.append(CanonicalMessage(role="compaction", text=summary, timestamp=ts_iso))
            continue

        if mtype == "user":
            text = (d.get("text") or "").strip()
            media = []
            for fitem in d.get("files") or []:
                if isinstance(fitem, dict):
                    media.append(fitem.get("filename") or fitem.get("mime") or "file")
            if text or media:
                messages.append(CanonicalMessage(role="user", text=text, timestamp=ts_iso, media=media))
            continue

        if mtype == "assistant":
            mod_obj = d.get("model") or {}
            if isinstance(mod_obj, dict):
                prov = mod_obj.get("providerID") or ""
                mod = mod_obj.get("id") or ""
                full_m = f"{prov}/{mod}" if prov and mod else (mod or "")
            else:
                full_m = str(mod_obj or "")
            if full_m and full_m not in models_used:
                models_used.append(full_m)

            content_blocks = d.get("content") or []
            if not content_blocks and mid in parts_by_msg:
                content_blocks = parts_by_msg[mid]

            texts: List[str] = []
            thinkings: List[str] = []
            tool_calls: List[ToolCallItem] = []
            tool_results: List[ToolResultItem] = []

            for block in content_blocks:
                if not isinstance(block, dict):
                    continue
                bt = block.get("type")
                if bt == "text" and block.get("text"):
                    texts.append(str(block["text"]))
                elif bt == "reasoning" and block.get("text"):
                    thinkings.append(str(block["text"]))
                elif bt == "tool":
                    tc_id = str(block.get("id") or f"call_{short_hex_id()}")
                    tc_name = str(block.get("name") or "tool")
                    st = block.get("state") or {}
                    raw_inp = st.get("input")
                    if isinstance(raw_inp, str):
                        raw_inp = safe_json_loads(raw_inp)
                    tc_args = raw_inp if isinstance(raw_inp, dict) else ({"input": raw_inp} if raw_inp is not None else {})
                    tool_calls.append(ToolCallItem(id=tc_id, name=tc_name, arguments=tc_args))
                    for fp in _extract_files_from_tool(tc_name, tc_args):
                        if fp not in files_seen:
                            files_seen.add(fp)
                            files_touched.append(fp)

                    out_parts: List[str] = []
                    for citem in st.get("content") or []:
                        if isinstance(citem, dict):
                            if citem.get("type") == "text" and citem.get("text"):
                                out_parts.append(str(citem["text"]))
                            elif citem.get("type") == "file" and citem.get("uri"):
                                out_parts.append(f"[File: {citem['uri']}]")
                    is_err = st.get("status") == "error"
                    if is_err and st.get("error"):
                        err_val = st["error"]
                        out_parts.append(json.dumps(err_val, ensure_ascii=False) if isinstance(err_val, dict) else str(err_val))
                    tool_results.append(ToolResultItem(
                        tool_call_id=tc_id,
                        tool_name=tc_name,
                        content="\n".join(out_parts),
                        is_error=is_err,
                        timestamp=ts_iso,
                    ))

            if texts or thinkings or tool_calls:
                messages.append(CanonicalMessage(
                    role="assistant",
                    text="\n".join(texts).strip(),
                    thinking="\n".join(thinkings).strip(),
                    tool_calls=tool_calls,
                    timestamp=ts_iso,
                    model=full_m or None,
                ))
                for tr in tool_results:
                    messages.append(CanonicalMessage(role="toolResult", tool_result=tr, timestamp=ts_iso))

    normalized = _ensure_paired_tool_calls(messages)
    updated_info = SessionInfo(
        source="opencode",
        id=session_info.id,
        title=session_info.title,
        cwd=session_info.cwd,
        updated_at=session_info.updated_at,
        created_at=session_info.created_at,
        size_bytes=session_info.size_bytes,
        path=session_info.path,
        status=session_info.status,
        turn_count=sum(1 for m in normalized if m.role == "user"),
        extra=session_info.extra,
    )
    return ParsedSession(
        info=updated_info,
        messages=normalized,
        compaction_summary=compaction_summary,
        models_used=models_used,
        files_touched=files_touched,
        was_compacted=was_compacted,
    )


# =============================================================================
# AGY -> OMP Native Exporter
# =============================================================================

def _map_tool_to_omp(name: str, args: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    omp_name = AGY_TO_OMP_TOOL_MAP.get(name, name)
    param_map = OMP_TOOL_PARAM_MAP.get(omp_name)
    if not param_map:
        return omp_name, args
    mapped: Dict[str, Any] = {}
    for k, v in args.items():
        mapped_k = param_map.get(k, k)
        mapped[mapped_k] = v
    return omp_name, mapped


def _detect_omp_default_model() -> Tuple[str, str]:
    """
    Detect the user's configured default OMP (provider, model_id) from
    ~/.omp/agent/config.yml (modelRoles.default) or most recent OMP session.
    """
    cfg_path = OMP_AGENT_DIR / "config.yml"
    if cfg_path.is_file():
        try:
            text = cfg_path.read_text(encoding="utf-8", errors="replace")
            # Simple parser for:
            # modelRoles:
            #   default: provider/model-id[:thinking]
            m = re.search(r"modelRoles\s*:\s*(?:\n[ \t]+[^\n]*)*?\n[ \t]+default\s*:\s*[\"']?([^\"'\s#]+)", text)
            if m:
                spec = m.group(1).strip()
                # Strip trailing :thinkingLevel (e.g. :high, :auto, :off, :medium, :low, :xhigh, :max)
                spec = re.sub(r":(off|minimal|low|medium|high|xhigh|max|auto)$", "", spec)
                if "/" in spec:
                    prov, mod = spec.split("/", 1)
                    return prov, mod
        except Exception:
            pass

    # Fallback: read model_change from newest OMP session
    for s in list_omp_sessions(limit=5):
        try:
            with open(s.path, "r", encoding="utf-8", errors="replace") as f:
                for _ in range(15):
                    line = f.readline()
                    if not line:
                        break
                    obj = json.loads(line)
                    if obj.get("type") == "model_change":
                        m_str = obj.get("model", "")
                        if "/" in m_str:
                            prov, mod = m_str.split("/", 1)
                            return prov, mod
                        if obj.get("provider") and obj.get("modelId"):
                            return obj["provider"], obj["modelId"]
        except Exception:
            continue
    return "antigravity", "gemini"


def _make_omp_title_line(title: str, updated_at: str) -> str:
    """Create OMP's padded v1 title header line (~256 bytes)."""
    base = {
        "type": "title",
        "v": 1,
        "title": title,
        "source": "user",
        "updatedAt": updated_at,
        "pad": "",
    }
    raw_len = len(json.dumps(base, ensure_ascii=False))
    pad_len = max(16, 250 - raw_len)
    base["pad"] = " " * pad_len
    return json.dumps(base, ensure_ascii=False)


def _export_parsed_to_omp(
    parsed: ParsedSession,
    source_tag: str,
    cwd: Optional[str] = None,
    target_cwd: Optional[str] = None,
    mode: str = "full",
    include_thinking: bool = True,
    max_tool_output_chars: int = 16000,
    title_override: Optional[str] = None,
    omp_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Write any ParsedSession (AGY or OpenCode) into a native resumable OMP v3 .jsonl session file."""
    if mode not in ("full", "compact", "conversation"):
        raise ValueError(f"Invalid mode {mode!r}. Use 'full', 'compact', or 'conversation'.")

    effective_cwd = os.path.abspath(
        os.path.expanduser(target_cwd or parsed.info.cwd or cwd or os.getcwd())
    )
    omp_dir = resolve_omp_session_dir(effective_cwd)
    omp_dir.mkdir(parents=True, exist_ok=True)

    new_id = str(uuid.uuid4())
    created_iso = now_iso()
    file_ts = created_iso.replace(":", "-").replace(".", "-")
    out_path = omp_dir / f"{file_ts}_{new_id}.jsonl"

    badge = f"[{source_tag.upper()}]"
    clean_title = title_override or parsed.info.title or f"Imported {source_tag.upper()} {parsed.info.id[:8]}"
    if not title_override and not clean_title.startswith(badge):
        clean_title = f"{badge} {clean_title}"

    if omp_model and "/" in omp_model:
        omp_provider, omp_model_id = omp_model.split("/", 1)
    else:
        omp_provider, omp_model_id = _detect_omp_default_model()

    lines: List[str] = []
    lines.append(_make_omp_title_line(clean_title, created_iso))
    lines.append(json.dumps({
        "type": "session",
        "version": 3,
        "id": new_id,
        "timestamp": created_iso,
        "cwd": effective_cwd,
        "title": clean_title,
        "titleSource": "user",
    }, ensure_ascii=False))

    parent_id: Optional[str] = None

    def append_entry(entry: Dict[str, Any]) -> str:
        nonlocal parent_id
        eid = short_hex_id()
        entry["id"] = eid
        entry["parentId"] = parent_id
        lines.append(json.dumps(entry, ensure_ascii=False))
        parent_id = eid
        return eid

    # Set OMP's active model so `omp -r <id>` restores cleanly without SessionModelRestoreError
    if omp_provider != "antigravity":
        append_entry({
            "type": "model_change",
            "timestamp": created_iso,
            "model": f"{omp_provider}/{omp_model_id}",
            "resolvedModelIsFallback": False,
        })

    # Record provenance metadata as a custom entry
    append_entry({
        "type": "custom",
        "customType": "session-bridge-import",
        "timestamp": created_iso,
        "data": {
            "source": source_tag,
            "sourceSessionId": parsed.info.id,
            "sourceTitle": parsed.info.title,
            "sourceCwd": parsed.info.cwd,
            "mode": mode,
            "importedAt": created_iso,
        },
    })

    empty_usage = {
        "input": 0,
        "output": 0,
        "cacheRead": 0,
        "cacheWrite": 0,
        "totalTokens": 0,
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0},
    }

    written_messages = 0
    tool_id_map: Dict[str, Tuple[str, str]] = {}
    hist_api = f"imported-{source_tag}"
    hist_provider = "antigravity" if source_tag == "agy" else source_tag

    if mode == "full":
        for msg in parsed.messages:
            ts_iso = normalize_iso(msg.timestamp)
            ts_ms = parse_iso_to_ms(msg.timestamp)

            if msg.role == "compaction" and msg.text:
                append_entry({
                    "type": "message",
                    "timestamp": ts_iso,
                    "message": {
                        "role": "user",
                        "content": [{"type": "text", "text": f"[Prior Session Compaction Summary]\n\n{msg.text}"}],
                        "attribution": "user",
                        "timestamp": ts_ms,
                    },
                })
                written_messages += 1

            elif msg.role == "user":
                if not msg.text:
                    continue
                append_entry({
                    "type": "message",
                    "timestamp": ts_iso,
                    "message": {
                        "role": "user",
                        "content": [{"type": "text", "text": msg.text}],
                        "attribution": "user",
                        "timestamp": ts_ms,
                    },
                })
                written_messages += 1

            elif msg.role == "assistant":
                blocks: List[Dict[str, Any]] = []
                if include_thinking and msg.thinking:
                    blocks.append({"type": "thinking", "thinking": msg.thinking})
                if msg.text:
                    blocks.append({"type": "text", "text": msg.text})
                for tc in msg.tool_calls:
                    omp_name, omp_args = _map_tool_to_omp(tc.name, tc.arguments)
                    omp_tc_id = tc.id
                    tool_id_map[tc.id] = (omp_tc_id, omp_name)
                    blocks.append({
                        "type": "toolCall",
                        "id": omp_tc_id,
                        "name": omp_name,
                        "arguments": omp_args,
                    })
                if not blocks:
                    continue
                append_entry({
                    "type": "message",
                    "timestamp": ts_iso,
                    "message": {
                        "role": "assistant",
                        "content": blocks,
                        "api": hist_api,
                        "provider": hist_provider,
                        "model": msg.model or omp_model_id,
                        "usage": empty_usage,
                        "stopReason": "toolUse" if msg.tool_calls else "stop",
                        "timestamp": ts_ms,
                    },
                })
                written_messages += 1

            elif msg.role == "toolResult" and msg.tool_result:
                tr = msg.tool_result
                omp_tc_id, omp_name = tool_id_map.get(tr.tool_call_id, (tr.tool_call_id, tr.tool_name))
                text = truncate_text(tr.content, max_tool_output_chars) if max_tool_output_chars > 0 else tr.content
                if tr.media:
                    text = (text + "\n" if text else "") + f"[Media: {', '.join(tr.media)}]"
                append_entry({
                    "type": "message",
                    "timestamp": ts_iso,
                    "message": {
                        "role": "toolResult",
                        "toolCallId": omp_tc_id,
                        "toolName": omp_name,
                        "content": [{"type": "text", "text": text or "(empty output)"}],
                        "isError": tr.is_error,
                        "timestamp": ts_ms,
                    },
                })
                written_messages += 1

    else:
        pending_tool_notes: List[str] = []
        pending_assistant_parts: List[str] = []
        pending_ts: Optional[str] = None
        pending_model: Optional[str] = None

        def flush_assistant() -> None:
            nonlocal pending_tool_notes, pending_assistant_parts, pending_ts, pending_model, written_messages
            parts: List[str] = []
            if mode == "compact" and pending_tool_notes:
                parts.append("<imported_tool_actions>\n" + "\n".join(pending_tool_notes) + "\n</imported_tool_actions>")
            if pending_assistant_parts:
                parts.append("\n\n".join(pending_assistant_parts))
            text = "\n\n".join(p for p in parts if p).strip()
            if text:
                append_entry({
                    "type": "message",
                    "timestamp": normalize_iso(pending_ts),
                    "message": {
                        "role": "assistant",
                        "content": [{"type": "text", "text": text}],
                        "api": hist_api,
                        "provider": hist_provider,
                        "model": pending_model or omp_model_id,
                        "usage": empty_usage,
                        "stopReason": "stop",
                        "timestamp": parse_iso_to_ms(pending_ts),
                    },
                })
                written_messages += 1
            pending_tool_notes = []
            pending_assistant_parts = []
            pending_ts = None
            pending_model = None

        for msg in parsed.messages:
            if msg.role == "compaction" and msg.text:
                flush_assistant()
                append_entry({
                    "type": "message",
                    "timestamp": normalize_iso(msg.timestamp),
                    "message": {
                        "role": "user",
                        "content": [{"type": "text", "text": f"[Prior Session Compaction Summary]\n\n{msg.text}"}],
                        "attribution": "user",
                        "timestamp": parse_iso_to_ms(msg.timestamp),
                    },
                })
                written_messages += 1
            elif msg.role == "user":
                flush_assistant()
                if msg.text:
                    append_entry({
                        "type": "message",
                        "timestamp": normalize_iso(msg.timestamp),
                        "message": {
                            "role": "user",
                            "content": [{"type": "text", "text": msg.text}],
                            "attribution": "user",
                            "timestamp": parse_iso_to_ms(msg.timestamp),
                        },
                    })
                    written_messages += 1
            elif msg.role == "assistant":
                pending_ts = msg.timestamp or pending_ts
                pending_model = msg.model or pending_model
                if msg.text:
                    pending_assistant_parts.append(msg.text)
                if mode == "compact":
                    for tc in msg.tool_calls:
                        arg_preview = _summarize_tool_args(tc.name, tc.arguments)
                        pending_tool_notes.append(f"- `{tc.name}`({arg_preview})")
            elif msg.role == "toolResult" and mode == "compact" and msg.tool_result:
                tr = msg.tool_result
                if tr.is_error:
                    first_line = (tr.content.splitlines()[0] if tr.content else "error")[:160]
                    pending_tool_notes.append(f"  - error: {first_line}")

        flush_assistant()

    if omp_provider != "antigravity":
        append_entry({
            "type": "model_change",
            "timestamp": now_iso(),
            "model": f"{omp_provider}/{omp_model_id}",
            "resolvedModelIsFallback": False,
        })

    fd, tmp_name = tempfile.mkstemp(prefix=".bridge_", suffix=".jsonl", dir=str(omp_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmpf:
            tmpf.write("\n".join(lines) + "\n")
        os.replace(tmp_name, out_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise

    res: Dict[str, Any] = {
        "status": "ok",
        "source": source_tag,
        "source_id": parsed.info.id,
        "source_title": parsed.info.title,
        "omp_session_id": new_id,
        "omp_session_path": str(out_path),
        "cwd": effective_cwd,
        "title": clean_title,
        "mode": mode,
        "messages_written": written_messages,
        "resume_command": f'cd "{effective_cwd}" && omp -r {new_id}',
    }
    if source_tag == "agy":
        res["source_agy_id"] = parsed.info.id
    elif source_tag == "opencode":
        res["source_opencode_id"] = parsed.info.id
    return res


def export_agy_to_omp(
    session_selector: str = "latest",
    cwd: Optional[str] = None,
    target_cwd: Optional[str] = None,
    mode: str = "full",
    include_thinking: bool = True,
    max_tool_output_chars: int = 16000,
    title_override: Optional[str] = None,
    omp_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Convert an AGY conversation into a native resumable OMP v3 .jsonl session file."""
    sinfo = resolve_session("agy", session_selector, cwd=cwd)
    parsed = parse_agy_session(sinfo)
    return _export_parsed_to_omp(
        parsed,
        source_tag="agy",
        cwd=cwd,
        target_cwd=target_cwd,
        mode=mode,
        include_thinking=include_thinking,
        max_tool_output_chars=max_tool_output_chars,
        title_override=title_override,
        omp_model=omp_model,
    )


def export_opencode_to_omp(
    session_selector: str = "latest",
    cwd: Optional[str] = None,
    target_cwd: Optional[str] = None,
    mode: str = "full",
    include_thinking: bool = True,
    max_tool_output_chars: int = 16000,
    title_override: Optional[str] = None,
    omp_model: Optional[str] = None,
    respect_compaction: bool = True,
) -> Dict[str, Any]:
    """Convert an OpenCode v2 session into a native resumable OMP v3 .jsonl session file."""
    sinfo = resolve_session("opencode", session_selector, cwd=cwd)
    parsed = parse_opencode_session(sinfo, respect_compaction=respect_compaction)
    return _export_parsed_to_omp(
        parsed,
        source_tag="opencode",
        cwd=cwd,
        target_cwd=target_cwd,
        mode=mode,
        include_thinking=include_thinking,
        max_tool_output_chars=max_tool_output_chars,
        title_override=title_override,
        omp_model=omp_model,
    )


# =============================================================================
# OMP / AGY -> OpenCode v2 Native Exporter
# =============================================================================

def _detect_opencode_default_model() -> Tuple[str, str]:
    """Read default (providerID, model_id) from ~/.config/opencode/opencode.json."""
    cfg_path = HOME / ".config" / "opencode" / "opencode.json"
    if cfg_path.is_file():
        try:
            d = json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
            m = d.get("model")
            if isinstance(m, str) and "/" in m:
                prov, mid = m.split("/", 1)
                return prov, mid
            if isinstance(m, dict) and m.get("providerID") and m.get("model"):
                return str(m["providerID"]), str(m["model"])
        except Exception:
            pass
    return "litellm", "smart-router-coder"


def _lookup_opencode_project_id(directory: str) -> str:
    if not OPENCODE_DB.is_file():
        return "global"
    norm = os.path.abspath(directory)
    con = None
    try:
        con = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=3.0)
        row = con.execute("SELECT id FROM project WHERE worktree = ? LIMIT 1", (norm,)).fetchone()
        if row and row[0]:
            return str(row[0])
    except Exception:
        pass
    finally:
        if con:
            con.close()
    return "global"


def build_opencode_v2_payload(
    parsed: ParsedSession,
    effective_cwd: str,
    mode: str = "full",
    include_thinking: bool = True,
    max_tool_output_chars: int = 16000,
    title_override: Optional[str] = None,
    opencode_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a valid OpenCode v2.4+ session import JSON payload from a ParsedSession."""
    if mode not in ("full", "compact", "conversation"):
        raise ValueError(f"Invalid mode {mode!r}. Use 'full', 'compact', or 'conversation'.")

    created_ms = parse_iso_to_ms(parsed.info.created_at)
    updated_ms = max(created_ms, parse_iso_to_ms(parsed.info.updated_at))
    ses_id = _generate_opencode_id("ses", created_ms)

    badge = f"[{parsed.info.source.upper()}]"
    clean_title = title_override or parsed.info.title or f"Imported {parsed.info.source.upper()} {parsed.info.id[:8]}"
    if not title_override and not clean_title.startswith(badge):
        clean_title = f"{badge} {clean_title}"

    if opencode_model and "/" in opencode_model:
        oc_prov, oc_mod = opencode_model.split("/", 1)
    else:
        oc_prov, oc_mod = _detect_opencode_default_model()

    # Ensure strictly monotonic message timestamps so OpenCode orders turns reliably
    last_ts = created_ms

    def next_ts(ts_iso: Optional[str]) -> int:
        nonlocal last_ts
        val = parse_iso_to_ms(ts_iso) if ts_iso else last_ts
        if val < last_ts:
            val = last_ts
        last_ts = val + 1
        return val

    empty_tokens = {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}
    v2_messages: List[Dict[str, Any]] = []

    if mode == "full":
        msgs = _ensure_paired_tool_calls(parsed.messages)
        i = 0
        n = len(msgs)
        while i < n:
            m = msgs[i]
            t_ms = next_ts(m.timestamp)
            mid = _generate_opencode_id("msg", t_ms)

            if m.role == "compaction" and m.text:
                v2_messages.append({
                    "id": mid,
                    "type": "compaction",
                    "status": "completed",
                    "reason": "auto",
                    "summary": m.text,
                    "time": {"created": t_ms},
                })
                i += 1
                continue

            if m.role == "user":
                if m.text:
                    v2_messages.append({
                        "id": mid,
                        "type": "user",
                        "text": m.text,
                        "files": [],
                        "time": {"created": t_ms},
                    })
                i += 1
                continue

            if m.role == "assistant":
                # Collect paired toolResult messages immediately following this assistant turn
                tr_by_id: Dict[str, ToolResultItem] = {}
                j = i + 1
                while j < n and msgs[j].role == "toolResult":
                    tr = msgs[j].tool_result
                    if tr:
                        tr_by_id[tr.tool_call_id] = tr
                    j += 1

                content: List[Dict[str, Any]] = []
                if include_thinking and m.thinking:
                    content.append({
                        "type": "reasoning",
                        "text": m.thinking,
                        "time": {"created": t_ms, "completed": t_ms},
                    })
                if m.text:
                    content.append({"type": "text", "text": m.text})
                for tc in m.tool_calls:
                    t_name, t_args = _map_tool_to_omp(tc.name, tc.arguments)
                    tr = tr_by_id.get(tc.id)
                    out_txt = ""
                    if tr:
                        raw_out = tr.content or ""
                        if max_tool_output_chars > 0:
                            raw_out = truncate_text(raw_out, max_tool_output_chars)
                        if tr.is_error and raw_out and not raw_out.startswith("ERROR"):
                            raw_out = f"ERROR: {raw_out}"
                        out_txt = raw_out
                    content.append({
                        "type": "tool",
                        "id": tc.id,
                        "name": t_name,
                        "executed": False,
                        "state": {
                            "status": "completed",
                            "input": t_args if isinstance(t_args, dict) else {"value": t_args},
                            "content": [{"type": "text", "text": out_txt}],
                        },
                        "time": {"created": t_ms, "ran": t_ms, "completed": t_ms},
                    })

                if content:
                    v2_messages.append({
                        "id": mid,
                        "type": "assistant",
                        "agent": "build",
                        "model": {"id": oc_mod, "providerID": oc_prov},
                        "content": content,
                        "finish": "tool-calls" if m.tool_calls else "stop",
                        "cost": 0,
                        "tokens": empty_tokens,
                        "time": {"created": t_ms, "completed": t_ms},
                    })
                i = j
                continue

            i += 1
    else:
        pending_tools: List[str] = []
        pending_texts: List[str] = []
        pending_ts: Optional[str] = None

        def flush_asst() -> None:
            nonlocal pending_tools, pending_texts, pending_ts
            parts: List[str] = []
            if mode == "compact" and pending_tools:
                parts.append("<imported_tool_actions>\n" + "\n".join(pending_tools) + "\n</imported_tool_actions>")
            if pending_texts:
                parts.append("\n\n".join(pending_texts))
            joined = "\n\n".join(p for p in parts if p).strip()
            if joined:
                t_ms = next_ts(pending_ts)
                v2_messages.append({
                    "id": _generate_opencode_id("msg", t_ms),
                    "type": "assistant",
                    "agent": "build",
                    "model": {"id": oc_mod, "providerID": oc_prov},
                    "content": [{"type": "text", "text": joined}],
                    "finish": "stop",
                    "cost": 0,
                    "tokens": empty_tokens,
                    "time": {"created": t_ms, "completed": t_ms},
                })
            pending_tools = []
            pending_texts = []
            pending_ts = None

        for m in parsed.messages:
            if m.role == "compaction" and m.text:
                flush_asst()
                t_ms = next_ts(m.timestamp)
                v2_messages.append({
                    "id": _generate_opencode_id("msg", t_ms),
                    "type": "compaction",
                    "status": "completed",
                    "reason": "auto",
                    "summary": m.text,
                    "time": {"created": t_ms},
                })
            elif m.role == "user":
                flush_asst()
                if m.text:
                    t_ms = next_ts(m.timestamp)
                    v2_messages.append({
                        "id": _generate_opencode_id("msg", t_ms),
                        "type": "user",
                        "text": m.text,
                        "files": [],
                        "time": {"created": t_ms},
                    })
            elif m.role == "assistant":
                pending_ts = m.timestamp or pending_ts
                if m.text:
                    pending_texts.append(m.text)
                if mode == "compact":
                    for tc in m.tool_calls:
                        pending_tools.append(f"- `{tc.name}`({_summarize_tool_args(tc.name, tc.arguments)})")
            elif m.role == "toolResult" and mode == "compact" and m.tool_result and m.tool_result.is_error:
                first_line = (m.tool_result.content.splitlines()[0] if m.tool_result.content else "error")[:160]
                pending_tools.append(f"  - error: {first_line}")
        flush_asst()

    idle_ts = max(updated_ms, last_ts) + 1
    v2_messages.append({
        "id": _generate_opencode_id("msg", idle_ts),
        "type": "idle",
        "outcome": "succeeded",
        "time": {"created": idle_ts},
    })

    return {
        "info": {
            "id": ses_id,
            "projectID": _lookup_opencode_project_id(effective_cwd),
            "cost": 0,
            "tokens": empty_tokens,
            "outcome": "succeeded",
            "time": {
                "created": created_ms,
                "updated": idle_ts,
                "idle": idle_ts,
                "viewed": idle_ts,
            },
            "title": clean_title,
            "location": {"directory": effective_cwd},
        },
        "messages": v2_messages,
    }


def export_to_opencode(
    source: str,
    session_selector: str = "latest",
    cwd: Optional[str] = None,
    target_cwd: Optional[str] = None,
    mode: str = "full",
    include_thinking: bool = True,
    max_tool_output_chars: int = 16000,
    title_override: Optional[str] = None,
    opencode_model: Optional[str] = None,
    respect_compaction: bool = True,
    file_only: bool = False,
) -> Dict[str, Any]:
    """Convert an OMP or AGY session into OpenCode v2 format and import it via `opencode session import`."""
    if source not in ("omp", "agy"):
        raise ValueError(f"Unsupported source for OpenCode export: {source!r}")

    sinfo = resolve_session(source, session_selector, cwd=cwd)
    parsed = (
        parse_omp_session(sinfo, respect_compaction=respect_compaction)
        if source == "omp"
        else parse_agy_session(sinfo)
    )

    effective_cwd = os.path.abspath(
        os.path.expanduser(target_cwd or parsed.info.cwd or cwd or os.getcwd())
    )
    payload = build_opencode_v2_payload(
        parsed,
        effective_cwd=effective_cwd,
        mode=mode,
        include_thinking=include_thinking,
        max_tool_output_chars=max_tool_output_chars,
        title_override=title_override,
        opencode_model=opencode_model,
    )
    ses_id = payload["info"]["id"]

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    export_json_path = EXPORTS_DIR / f"opencode_v2_{source}_{parsed.info.id}.json"
    export_json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    imported_id = ses_id
    if not file_only:
        oc_bin = _find_opencode_bin()
        proc = subprocess.run(
            [oc_bin, "session", "import", "--directory", effective_cwd, str(export_json_path)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"opencode session import failed (exit {proc.returncode}): "
                f"{(proc.stderr or proc.stdout).strip()[:600]}"
            )
        m = re.search(r"Imported session:\s*(\S+)", proc.stdout)
        if m:
            imported_id = m.group(1)

    return {
        "status": "ok",
        "source": source,
        "source_id": parsed.info.id,
        "source_title": parsed.info.title,
        "opencode_session_id": imported_id,
        "export_json_path": str(export_json_path),
        "cwd": effective_cwd,
        "title": payload["info"]["title"],
        "mode": mode,
        "respect_compaction": respect_compaction,
        "messages_written": len(payload["messages"]),
        "imported": not file_only,
        "resume_command": f'cd "{effective_cwd}" && opencode -s {imported_id}',
    }


def export_omp_to_opencode(**kwargs: Any) -> Dict[str, Any]:
    return export_to_opencode(source="omp", **kwargs)


def export_agy_to_opencode(**kwargs: Any) -> Dict[str, Any]:
    return export_to_opencode(source="agy", **kwargs)


# =============================================================================
# Formatting / Context Handoff (OMP <-> AGY)
# =============================================================================

def _summarize_tool_args(name: str, args: Dict[str, Any]) -> str:
    if not args:
        return ""
    parts = []
    for k, v in list(args.items())[:4]:
        if isinstance(v, str):
            s = v.replace("\n", "\\n")
            if len(s) > 100:
                s = s[:97] + "..."
            parts.append(f"{k}={s!r}")
        else:
            s = json.dumps(v, ensure_ascii=False)
            if len(s) > 100:
                s = s[:97] + "..."
            parts.append(f"{k}={s}")
    return ", ".join(parts)


def render_turn_markdown(
    msg: CanonicalMessage,
    include_tools: bool = True,
    include_thinking: bool = False,
    max_tool_output_chars: int = 2500,
) -> str:
    if msg.role == "compaction":
        return f"### [Prior Session Compaction Summary]\n\n{msg.text}\n"

    if msg.role == "user":
        ts_note = f" ({msg.timestamp})" if msg.timestamp else ""
        body = msg.text
        if msg.media:
            body += f"\n\n_[Attachments: {', '.join(msg.media)}]_"
        return f"### User{ts_note}\n\n{body}\n"

    if msg.role == "assistant":
        ts_note = f" ({msg.timestamp})" if msg.timestamp else ""
        model_note = f" [{msg.model}]" if msg.model else ""
        chunks = [f"### Assistant{model_note}{ts_note}"]
        if include_thinking and msg.thinking:
            chunks.append(f"<thinking>\n{msg.thinking}\n</thinking>")
        if msg.text:
            chunks.append(msg.text)
        if include_tools and msg.tool_calls:
            tc_lines = []
            for tc in msg.tool_calls:
                tc_lines.append(f"- Tool `{tc.name}`: {_summarize_tool_args(tc.name, tc.arguments)}")
            chunks.append("**Tool Calls:**\n" + "\n".join(tc_lines))
        if len(chunks) == 1:
            return ""
        return "\n\n".join(chunks) + "\n"

    if msg.role == "toolResult" and include_tools and msg.tool_result:
        tr = msg.tool_result
        status = "ERROR" if tr.is_error else "ok"
        out = truncate_text(tr.content.strip(), max_tool_output_chars) if max_tool_output_chars > 0 else tr.content.strip()
        if not out and tr.media:
            out = f"[Media: {', '.join(tr.media)}]"
        if not out:
            return ""
        return f"**Tool Result (`{tr.tool_name}`, {status}):**\n```text\n{out}\n```\n"

    return ""


def save_full_markdown_archive(
    parsed: ParsedSession,
    include_tools: bool = True,
    include_thinking: bool = False,
) -> Path:
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = EXPORTS_DIR / f"{parsed.info.source}_{parsed.info.id}.md"
    header = [
        f"# Imported {parsed.info.source.upper()} Session: {parsed.info.title}",
        "",
        f"- **Source**: `{parsed.info.source}`",
        f"- **Session ID**: `{parsed.info.id}`",
        f"- **Workspace (CWD)**: `{parsed.info.cwd}`",
        f"- **Updated**: `{parsed.info.updated_at}`",
        f"- **Models**: {', '.join(parsed.models_used) if parsed.models_used else 'unknown'}",
        f"- **Total Messages (active branch)**: {len(parsed.messages)}",
    ]
    if parsed.files_touched:
        header.append(f"- **Files Touched ({len(parsed.files_touched)})**: " + ", ".join(f"`{f}`" for f in parsed.files_touched[:40]))
    header.append("\n---\n")

    body_parts = []
    for m in parsed.messages:
        rendered = render_turn_markdown(
            m,
            include_tools=include_tools,
            include_thinking=include_thinking,
            max_tool_output_chars=8000,
        )
        if rendered:
            body_parts.append(rendered)

    out_path.write_text("\n".join(header) + "\n".join(body_parts), encoding="utf-8")
    return out_path


def format_session_handoff(
    parsed: ParsedSession,
    max_chars: int = 60000,
    include_tools: bool = True,
    include_thinking: bool = False,
    for_new_conversation: bool = False,
) -> Tuple[str, Path]:
    """
    Build a budget-aware structured handoff transcript and save the full verbatim
    markdown archive to disk so nothing is ever lost.
    """
    archive_path = save_full_markdown_archive(
        parsed,
        include_tools=include_tools,
        include_thinking=include_thinking,
    )

    intro = []
    if for_new_conversation:
        intro.append(
            f"You are continuing an imported session from **{parsed.info.source.upper()}**. "
            "Read the imported session context below carefully. Acknowledge that you have "
            "loaded the session and briefly summarize (in 3-6 bullets) the current state, "
            "key files, and next steps — do NOT run tools or modify files until I ask."
        )
        intro.append("")

    intro.extend([
        f"# Imported {parsed.info.source.upper()} Session Context",
        f"- **Title**: {parsed.info.title}",
        f"- **Source Session ID**: `{parsed.info.id}`",
        f"- **Workspace (CWD)**: `{parsed.info.cwd}`",
        f"- **Last Updated**: `{parsed.info.updated_at}`",
        f"- **Models Used**: {', '.join(parsed.models_used) if parsed.models_used else 'unknown'}",
        f"- **Full Verbatim Transcript Archive**: `{archive_path}`",
    ])
    if parsed.was_compacted:
        intro.append("- **Note**: Source session had prior compaction; latest compaction summary and subsequent turns are included below.")
    if parsed.files_touched:
        shown_files = parsed.files_touched[:30]
        more = f" (+{len(parsed.files_touched) - 30} more)" if len(parsed.files_touched) > 30 else ""
        intro.append(f"- **Key Files Referenced/Modified**: {', '.join(f'`{f}`' for f in shown_files)}{more}")
    intro.append("\n---\n")

    header_text = "\n".join(intro)

    # Render all messages on the active branch
    rendered_blocks: List[Tuple[int, str, str]] = []
    for idx, msg in enumerate(parsed.messages):
        md = render_turn_markdown(
            msg,
            include_tools=include_tools,
            include_thinking=include_thinking,
            max_tool_output_chars=2500 if include_tools else 0,
        )
        if md:
            rendered_blocks.append((idx, msg.role, md))

    budget = max(4000, max_chars - len(header_text) - 600)
    full_joined = "\n".join(b[2] for b in rendered_blocks)

    if len(full_joined) <= budget:
        body = full_joined
    else:
        # Preserve: (1) compaction summary or first user goal, + (2) as many most-recent blocks as fit
        head_blocks: List[str] = []
        used = 0
        head_end_idx = 0

        for idx, (orig_i, role, md) in enumerate(rendered_blocks):
            if role == "compaction" or (idx == 0 and role == "user"):
                capped = truncate_text(md, int(budget * 0.25))
                head_blocks.append(capped)
                used += len(capped) + 2
                head_end_idx = idx + 1
                if role == "user" and len(head_blocks) >= 2:
                    break
            elif head_blocks:
                break

        tail_blocks: List[str] = []
        remaining = budget - used - 300
        omitted_count = 0
        for idx in range(len(rendered_blocks) - 1, head_end_idx - 1, -1):
            _, _, md = rendered_blocks[idx]
            if len(md) + 2 <= remaining:
                tail_blocks.append(md)
                remaining -= len(md) + 2
            else:
                omitted_count = idx - head_end_idx + 1
                break
        tail_blocks.reverse()

        omission_note = (
            f"\n> _[{omitted_count} earlier middle entries omitted to fit the {max_chars:,}-char handoff budget. "
            f"Full verbatim transcript is saved at `{archive_path}` — read it or call `read_session_turns` if you need earlier details.]_\n"
            if omitted_count > 0
            else ""
        )
        body = "\n".join(head_blocks) + omission_note + "\n".join(tail_blocks)

    return header_text + body, archive_path


def read_session_turns(
    source: str,
    session_selector: str = "latest",
    cwd: Optional[str] = None,
    start_turn: int = 0,
    limit: int = 15,
    include_tools: bool = True,
    include_thinking: bool = False,
    respect_compaction: bool = True,
) -> Dict[str, Any]:
    sinfo = resolve_session(source, session_selector, cwd=cwd)
    if sinfo.source == "omp":
        parsed = parse_omp_session(sinfo, respect_compaction=respect_compaction)
    elif sinfo.source == "opencode":
        parsed = parse_opencode_session(sinfo, respect_compaction=respect_compaction)
    else:
        parsed = parse_agy_session(sinfo)
    total = len(parsed.messages)
    start = max(0, start_turn)
    end = min(total, start + max(1, limit))
    chunks = []
    for idx in range(start, end):
        md = render_turn_markdown(
            parsed.messages[idx],
            include_tools=include_tools,
            include_thinking=include_thinking,
            max_tool_output_chars=4000,
        )
        if md:
            chunks.append(f"<!-- msg #{idx} -->\n{md}")
    return {
        "source": source,
        "session_id": parsed.info.id,
        "title": parsed.info.title,
        "cwd": parsed.info.cwd,
        "total_messages": total,
        "start_index": start,
        "end_index": end,
        "has_more": end < total,
        "content": "\n".join(chunks),
    }


# =============================================================================
# OMP -> AGY Exporter
# =============================================================================

def _create_agy_via_ls_api(
    title: str,
    prompt_text: str,
    model: Optional[str] = None,
    project_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not ls_addr or not csrf:
        return None
    url = f"http://{ls_addr}/product.v1.ConversationService/CreateConversation"
    payload: Dict[str, Any] = {
        "title": title,
        "tags": ["imported-from-omp"],
        "prompt": [{"text": prompt_text}],
    }
    if model:
        payload["model"] = model
    pid = project_id or os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    if pid:
        payload["projectId"] = pid

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            conv = data.get("conversation") or {}
            if conv.get("id"):
                return {
                    "method": "conversation_service_api",
                    "agy_conversation_id": conv["id"],
                    "conversation": conv,
                }
    except Exception:
        return None
    return None


def _create_agy_via_cli_seed(
    cwd: str,
    prompt_text: str,
    model: Optional[str] = None,
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    agy_bin = shutil.which("agy") or str(HOME / ".local" / "bin" / "agy")
    if not os.path.exists(agy_bin):
        raise FileNotFoundError("`agy` binary not found in PATH or ~/.local/bin/agy")

    cmd = [agy_bin, "-p", prompt_text, "--output-format", "json", "--mode", "plan"]
    if model:
        cmd.extend(["--model", model])

    proc = subprocess.run(
        cmd,
        cwd=cwd if os.path.isdir(cwd) else None,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"agy -p failed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()[:600]}"
        )

    conv_id = ""
    reply = ""
    raw_out = proc.stdout.strip()
    try:
        obj = json.loads(raw_out)
        conv_id = (
            obj.get("conversation_id")
            or obj.get("conversationId")
            or obj.get("session_id")
            or obj.get("id")
            or ""
        )
        reply = obj.get("response") or obj.get("result") or obj.get("text") or ""
    except Exception:
        # Check if output had multiple JSON lines
        for line in reversed(raw_out.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
                conv_id = (
                    obj.get("conversation_id")
                    or obj.get("conversationId")
                    or obj.get("session_id")
                    or obj.get("id")
                    or ""
                )
                reply = obj.get("response") or obj.get("result") or obj.get("text") or ""
                if conv_id:
                    break
            except Exception:
                continue

    # Fallback: detect newest AGY conversation in that cwd from conversation_summaries.db
    if not conv_id:
        recent = list_agy_sessions(cwd=cwd, limit=1)
        if recent:
            conv_id = recent[0].id

    return {
        "method": "agy_cli_seed",
        "agy_conversation_id": conv_id,
        "ack_summary": reply[:1500] if isinstance(reply, str) else "",
    }


def _export_parsed_to_agy(
    parsed: ParsedSession,
    cwd: Optional[str] = None,
    max_chars: int = 60000,
    include_tools: bool = True,
    include_thinking: bool = False,
    create_conversation: bool = True,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    src = parsed.info.source
    effective_cwd = parsed.info.cwd or cwd or os.getcwd()

    handoff_text, archive_path = format_session_handoff(
        parsed,
        max_chars=max_chars,
        include_tools=include_tools,
        include_thinking=include_thinking,
        for_new_conversation=True,
    )

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    handoff_path = EXPORTS_DIR / f"handoff_{src}_{parsed.info.id}.md"
    handoff_path.write_text(handoff_text, encoding="utf-8")

    badge = f"[{src.upper()}]"
    title = parsed.info.title or f"{src.upper()} {parsed.info.id[:8]}"
    if not title.startswith(badge):
        title = f"{badge} {title}"

    result: Dict[str, Any] = {
        "status": "ok",
        "source": src,
        "source_id": parsed.info.id,
        "source_title": parsed.info.title,
        "cwd": effective_cwd,
        "archive_path": str(archive_path),
        "handoff_path": str(handoff_path),
        "handoff_chars": len(handoff_text),
    }
    if src == "omp":
        result["source_omp_id"] = parsed.info.id
    elif src == "opencode":
        result["source_opencode_id"] = parsed.info.id

    if create_conversation:
        api_res = _create_agy_via_ls_api(title=title, prompt_text=handoff_text, model=model)
        if api_res:
            result.update(api_res)
            cid = api_res["agy_conversation_id"]
            result["resume_command"] = f'cd "{effective_cwd}" && agy -r {cid}'
        else:
            cli_res = _create_agy_via_cli_seed(
                cwd=effective_cwd,
                prompt_text=handoff_text,
                model=model,
            )
            result.update(cli_res)
            cid = cli_res.get("agy_conversation_id", "")
            result["resume_command"] = (
                f'cd "{effective_cwd}" && agy -r {cid}'
                if cid
                else f'cd "{effective_cwd}" && agy -c'
            )
    else:
        result["method"] = "handoff_file"
        result["launch_command"] = (
            f'cd "{effective_cwd}" && agy -i "$(cat "{handoff_path}")"'
        )

    return result


def export_omp_to_agy(
    session_selector: str = "latest",
    cwd: Optional[str] = None,
    max_chars: int = 60000,
    include_tools: bool = True,
    include_thinking: bool = False,
    create_conversation: bool = True,
    model: Optional[str] = None,
    respect_compaction: bool = True,
) -> Dict[str, Any]:
    """Export an OMP session to AGY."""
    sinfo = resolve_session("omp", session_selector, cwd=cwd)
    parsed = parse_omp_session(sinfo, respect_compaction=respect_compaction)
    return _export_parsed_to_agy(
        parsed,
        cwd=cwd,
        max_chars=max_chars,
        include_tools=include_tools,
        include_thinking=include_thinking,
        create_conversation=create_conversation,
        model=model,
    )


def export_opencode_to_agy(
    session_selector: str = "latest",
    cwd: Optional[str] = None,
    max_chars: int = 60000,
    include_tools: bool = True,
    include_thinking: bool = False,
    create_conversation: bool = True,
    model: Optional[str] = None,
    respect_compaction: bool = True,
) -> Dict[str, Any]:
    """Export an OpenCode v2 session to AGY."""
    sinfo = resolve_session("opencode", session_selector, cwd=cwd)
    parsed = parse_opencode_session(sinfo, respect_compaction=respect_compaction)
    return _export_parsed_to_agy(
        parsed,
        cwd=cwd,
        max_chars=max_chars,
        include_tools=include_tools,
        include_thinking=include_thinking,
        create_conversation=create_conversation,
        model=model,
    )


# =============================================================================
# CLI Entrypoint
# =============================================================================

def _format_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def _print_sessions_table(sessions: List[SessionInfo]) -> None:
    if not sessions:
        print("No sessions found.")
        return
    print(f"{'SRC':<8} {'ID':<36} {'UPDATED':<20} {'SIZE':>9}  {'TITLE'}")
    print("-" * 114)
    for s in sessions:
        upd = s.updated_at[:19].replace("T", " ")
        title = (s.title or "(untitled)").replace("\n", " ")
        if len(title) > 48:
            title = title[:45] + "..."
        print(f"{s.source:<8} {s.id:<36} {upd:<20} {_format_size(s.size_bytes):>9}  {title}")
        if s.cwd:
            print(f"         cwd: {s.cwd}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="session-bridge",
        description="3-way session importer/exporter between oh-my-pi (omp), Antigravity CLI (agy), and OpenCode v2 (opencode).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    # list
    p_list = sub.add_parser("list", help="List omp, agy, and/or opencode sessions")
    p_list.add_argument("--source", choices=["all", "omp", "agy", "opencode", "oc"], default="all")
    p_list.add_argument("--cwd", help="Filter by workspace directory (use '.' for current dir)")
    p_list.add_argument("--query", help="Search title, ID, or cwd")
    p_list.add_argument("--limit", type=int, default=20)
    p_list.add_argument("--json", action="store_true", dest="as_json")

    # show
    p_show = sub.add_parser("show", help="Preview turns from an omp, agy, or opencode session")
    p_show.add_argument("source", choices=["omp", "agy", "opencode", "oc"])
    p_show.add_argument("session", nargs="?", default="latest")
    p_show.add_argument("--cwd", help="Scope lookup to workspace")
    p_show.add_argument("--start", type=int, default=0)
    p_show.add_argument("--limit", type=int, default=15)
    p_show.add_argument("--no-tools", action="store_true")
    p_show.add_argument("--thinking", action="store_true")

    # agy2omp
    p_a2o = sub.add_parser("agy2omp", aliases=["to-omp"], help="Import an AGY conversation into a native OMP session")
    p_a2o.add_argument("session", nargs="?", default="latest", help="AGY conversation ID, prefix, title query, or 'latest'")
    p_a2o.add_argument("--cwd", help="Filter AGY session lookup by workspace")
    p_a2o.add_argument("--target-cwd", help="Override target OMP workspace directory")
    p_a2o.add_argument("--mode", choices=["full", "compact", "conversation"], default="full",
                       help="full=native tool calls/results, compact=text+tool summary, conversation=text only")
    p_a2o.add_argument("--no-thinking", action="store_true", help="Exclude thinking blocks")
    p_a2o.add_argument("--title", help="Custom title for the OMP session")
    p_a2o.add_argument("--open", action="store_true", help="Immediately launch `omp -r <id>` in the workspace")
    p_a2o.add_argument("--json", action="store_true", dest="as_json")

    # omp2agy
    p_o2a = sub.add_parser("omp2agy", aliases=["to-agy"], help="Import an OMP session into AGY")
    p_o2a.add_argument("session", nargs="?", default="latest", help="OMP session ID, prefix, path, title query, or 'latest'")
    p_o2a.add_argument("--cwd", help="Filter OMP session lookup by workspace")
    p_o2a.add_argument("--max-chars", type=int, default=60000, help="Handoff character budget (full transcript always archived)")
    p_o2a.add_argument("--no-tools", action="store_true", help="Exclude tool call details from handoff")
    p_o2a.add_argument("--thinking", action="store_true", help="Include thinking blocks")
    p_o2a.add_argument("--all-history", action="store_true", help="Ignore OMP compaction boundary and include older turns")
    p_o2a.add_argument("--model", help="Optional AGY model override")
    mode_grp = p_o2a.add_mutually_exclusive_group()
    mode_grp.add_argument("--open", action="store_true", help="Launch interactive `agy -i` immediately in the workspace")
    mode_grp.add_argument("--create", action="store_true", help="Create a saved AGY conversation in the background (default if neither --open nor --file-only)")
    mode_grp.add_argument("--file-only", action="store_true", help="Only write the handoff markdown file without calling agy")
    p_o2a.add_argument("--json", action="store_true", dest="as_json")

    # omp2opencode
    p_o2oc = sub.add_parser("omp2opencode", aliases=["omp2oc"], help="Convert & import an OMP session into OpenCode v2")
    p_o2oc.add_argument("session", nargs="?", default="latest", help="OMP session ID, prefix, path, title query, or 'latest'")
    p_o2oc.add_argument("--cwd", help="Filter OMP session lookup by workspace")
    p_o2oc.add_argument("--target-cwd", help="Override target OpenCode project directory")
    p_o2oc.add_argument("--mode", choices=["full", "compact", "conversation"], default="full")
    p_o2oc.add_argument("--no-thinking", action="store_true", help="Exclude thinking blocks")
    p_o2oc.add_argument("--all-history", action="store_true", help="Ignore OMP compaction boundary and include all older turns")
    p_o2oc.add_argument("--title", help="Custom title for the OpenCode session")
    p_o2oc.add_argument("--model", help="OpenCode provider/model override (default from opencode.json)")
    p_o2oc.add_argument("--file-only", action="store_true", help="Write OpenCode v2 JSON without running `opencode session import`")
    p_o2oc.add_argument("--open", action="store_true", help="Immediately launch `opencode -s <id>` in the workspace")
    p_o2oc.add_argument("--json", action="store_true", dest="as_json")

    # agy2opencode
    p_a2oc = sub.add_parser("agy2opencode", aliases=["agy2oc"], help="Convert & import an AGY conversation into OpenCode v2")
    p_a2oc.add_argument("session", nargs="?", default="latest", help="AGY conversation ID, prefix, title query, or 'latest'")
    p_a2oc.add_argument("--cwd", help="Filter AGY lookup by workspace")
    p_a2oc.add_argument("--target-cwd", help="Override target OpenCode project directory")
    p_a2oc.add_argument("--mode", choices=["full", "compact", "conversation"], default="full")
    p_a2oc.add_argument("--no-thinking", action="store_true", help="Exclude thinking blocks")
    p_a2oc.add_argument("--title", help="Custom title for the OpenCode session")
    p_a2oc.add_argument("--model", help="OpenCode provider/model override (default from opencode.json)")
    p_a2oc.add_argument("--file-only", action="store_true", help="Write OpenCode v2 JSON without running `opencode session import`")
    p_a2oc.add_argument("--open", action="store_true", help="Immediately launch `opencode -s <id>` in the workspace")
    p_a2oc.add_argument("--json", action="store_true", dest="as_json")

    # opencode2omp
    p_oc2o = sub.add_parser("opencode2omp", aliases=["oc2omp"], help="Import an OpenCode v2 session into a native OMP session")
    p_oc2o.add_argument("session", nargs="?", default="latest", help="OpenCode session ID, prefix, title query, or 'latest'")
    p_oc2o.add_argument("--cwd", help="Filter OpenCode session lookup by workspace")
    p_oc2o.add_argument("--target-cwd", help="Override target OMP workspace directory")
    p_oc2o.add_argument("--mode", choices=["full", "compact", "conversation"], default="full")
    p_oc2o.add_argument("--no-thinking", action="store_true", help="Exclude thinking blocks")
    p_oc2o.add_argument("--all-history", action="store_true", help="Ignore compaction boundary")
    p_oc2o.add_argument("--title", help="Custom title for the OMP session")
    p_oc2o.add_argument("--open", action="store_true", help="Immediately launch `omp -r <id>` in the workspace")
    p_oc2o.add_argument("--json", action="store_true", dest="as_json")

    # opencode2agy
    p_oc2a = sub.add_parser("opencode2agy", aliases=["oc2agy"], help="Export an OpenCode v2 session into AGY")
    p_oc2a.add_argument("session", nargs="?", default="latest", help="OpenCode session ID, prefix, title query, or 'latest'")
    p_oc2a.add_argument("--cwd", help="Filter OpenCode lookup by workspace")
    p_oc2a.add_argument("--max-chars", type=int, default=60000)
    p_oc2a.add_argument("--no-tools", action="store_true")
    p_oc2a.add_argument("--thinking", action="store_true")
    p_oc2a.add_argument("--all-history", action="store_true")
    p_oc2a.add_argument("--model", help="Optional AGY model override")
    oc_mode_grp = p_oc2a.add_mutually_exclusive_group()
    oc_mode_grp.add_argument("--open", action="store_true")
    oc_mode_grp.add_argument("--create", action="store_true")
    oc_mode_grp.add_argument("--file-only", action="store_true")
    p_oc2a.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)

    def norm_cwd(val: Optional[str]) -> Optional[str]:
        if val is None:
            return None
        return os.path.abspath(os.path.expanduser(val))

    if args.cmd == "list":
        cwd_f = norm_cwd(args.cwd)
        src = "opencode" if args.source == "oc" else args.source
        items: List[SessionInfo] = []
        if src in ("all", "omp"):
            items.extend(list_omp_sessions(cwd=cwd_f, query=args.query, limit=args.limit))
        if src in ("all", "agy"):
            items.extend(list_agy_sessions(cwd=cwd_f, query=args.query, limit=args.limit))
        if src in ("all", "opencode"):
            items.extend(list_opencode_sessions(cwd=cwd_f, query=args.query, limit=args.limit))
        items.sort(key=lambda s: s.updated_at, reverse=True)
        items = items[:args.limit]
        if args.as_json:
            print(json.dumps([s.to_dict() for s in items], indent=2, ensure_ascii=False))
        else:
            _print_sessions_table(items)
        return 0

    if args.cmd == "show":
        src = "opencode" if args.source == "oc" else args.source
        res = read_session_turns(
            source=src,
            session_selector=args.session,
            cwd=norm_cwd(args.cwd),
            start_turn=args.start,
            limit=args.limit,
            include_tools=not args.no_tools,
            include_thinking=args.thinking,
        )
        print(f"# {res['source'].upper()} {res['session_id']} — {res['title']}")
        print(f"cwd: {res['cwd']} | messages {res['start_index']}..{res['end_index']} of {res['total_messages']}\n")
        print(res["content"])
        return 0

    if args.cmd in ("agy2omp", "to-omp", "opencode2omp", "oc2omp"):
        if args.cmd in ("opencode2omp", "oc2omp"):
            res = export_opencode_to_omp(
                session_selector=args.session,
                cwd=norm_cwd(args.cwd),
                target_cwd=norm_cwd(args.target_cwd),
                mode=args.mode,
                include_thinking=not args.no_thinking,
                title_override=args.title,
                respect_compaction=not args.all_history,
            )
            src_label = f"OpenCode {res['source_id']}"
        else:
            res = export_agy_to_omp(
                session_selector=args.session,
                cwd=norm_cwd(args.cwd),
                target_cwd=norm_cwd(args.target_cwd),
                mode=args.mode,
                include_thinking=not args.no_thinking,
                title_override=args.title,
            )
            src_label = f"AGY {res['source_agy_id']}"
        if args.as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Imported {src_label} -> OMP {res['omp_session_id']}")
            print(f"  Title:    {res['title']}")
            print(f"  CWD:      {res['cwd']}")
            print(f"  File:     {res['omp_session_path']}")
            print(f"  Messages: {res['messages_written']} (mode={res['mode']})")
            print(f"  Resume:   {res['resume_command']}")
        if args.open:
            omp_bin = shutil.which("omp") or str(HOME / ".local" / "bin" / "omp")
            os.chdir(res["cwd"])
            os.execv(omp_bin, [omp_bin, "-r", res["omp_session_id"]])
        return 0

    if args.cmd in ("omp2opencode", "omp2oc", "agy2opencode", "agy2oc"):
        src = "omp" if args.cmd in ("omp2opencode", "omp2oc") else "agy"
        res = export_to_opencode(
            source=src,
            session_selector=args.session,
            cwd=norm_cwd(args.cwd),
            target_cwd=norm_cwd(args.target_cwd),
            mode=args.mode,
            include_thinking=not args.no_thinking,
            title_override=args.title,
            opencode_model=args.model,
            respect_compaction=(not args.all_history) if src == "omp" else True,
            file_only=args.file_only,
        )
        if args.as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Imported {src.upper()} {res['source_id']} -> OpenCode {res['opencode_session_id']}")
            print(f"  Title:    {res['title']}")
            print(f"  CWD:      {res['cwd']}")
            print(f"  JSON:     {res['export_json_path']}")
            print(f"  Messages: {res['messages_written']} (mode={res['mode']}, imported={res['imported']})")
            print(f"  Resume:   {res['resume_command']}")
        if args.open and res["imported"]:
            oc_bin = _find_opencode_bin()
            if os.path.isdir(res["cwd"]):
                os.chdir(res["cwd"])
            os.execv(oc_bin, [oc_bin, "-s", res["opencode_session_id"]])
        return 0

    if args.cmd in ("omp2agy", "to-agy", "opencode2agy", "oc2agy"):
        fn = export_opencode_to_agy if args.cmd in ("opencode2agy", "oc2agy") else export_omp_to_agy
        if args.open:
            res = fn(
                session_selector=args.session,
                cwd=norm_cwd(args.cwd),
                max_chars=args.max_chars,
                include_tools=not args.no_tools,
                include_thinking=args.thinking,
                create_conversation=False,
                model=args.model,
                respect_compaction=not args.all_history,
            )
            handoff_text = Path(res["handoff_path"]).read_text(encoding="utf-8")
            agy_bin = shutil.which("agy") or str(HOME / ".local" / "bin" / "agy")
            target_dir = res["cwd"]
            if os.path.isdir(target_dir):
                os.chdir(target_dir)
            cmd = [agy_bin, "-i", handoff_text]
            if args.model:
                cmd.extend(["--model", args.model])
            os.execv(agy_bin, cmd)
            return 0

        res = fn(
            session_selector=args.session,
            cwd=norm_cwd(args.cwd),
            max_chars=args.max_chars,
            include_tools=not args.no_tools,
            include_thinking=args.thinking,
            create_conversation=not args.file_only,
            model=args.model,
            respect_compaction=not args.all_history,
        )
        if args.as_json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Exported {res['source'].upper()} {res['source_id']} ({res['source_title']})")
            print(f"  CWD:      {res['cwd']}")
            print(f"  Archive:  {res['archive_path']}")
            print(f"  Handoff:  {res['handoff_path']} ({res['handoff_chars']:,} chars)")
            if res.get("agy_conversation_id"):
                print(f"  AGY ID:   {res['agy_conversation_id']}")
                print(f"  Resume:   {res['resume_command']}")
            elif res.get("launch_command"):
                print(f"  Launch:   {res['launch_command']}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
