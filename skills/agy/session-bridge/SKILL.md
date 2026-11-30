---
name: session-bridge
description: >-
  Import and export sessions bidirectionally between Antigravity (agy) and
  oh-my-pi (omp). Use when the user asks to import an omp session into agy,
  export the current or another agy conversation to omp, list omp/agy sessions,
  or continue work from omp inside agy (or vice versa).
---

# OMP <-> AGY Session Bridge

Use the `session-bridge` MCP server tools (or the `omp-agy` CLI) to move sessions seamlessly between **oh-my-pi (`omp`)** and **Antigravity (`agy`)**.

## MCP Tools (`session-bridge`)

Prefer the MCP tools whenever available — they read `~/.omp/agent/sessions/` and `~/.gemini/antigravity-cli/` directly without sandbox issues.

| User intent | Tool to call | Key parameters |
|---|---|---|
| Show available sessions | `list_sessions` | `source: "omp" \| "agy" \| "all"`, `cwd`, `query`, `limit` |
| Pull an OMP session into **this** AGY conversation | `import_omp_session` | `session` (`"latest"`, ID prefix, path, or title query), `cwd` (current workspace), `max_chars` (default `60000`), `include_tools` |
| Export **this** (or any) AGY conversation to a native resumable OMP session | `export_agy_to_omp` | `session` (`"current"`, `"latest"`, or ID), `mode` (`"full"` \| `"compact"` \| `"conversation"`), `target_cwd`, `title` |
| Create a new saved AGY conversation from an OMP session | `export_omp_to_agy` | `session`, `cwd`, `create_conversation: true`, `model` |
| Inspect older turns of a huge session | `read_session_turns` | `source: "omp" \| "agy"`, `session`, `start_turn`, `limit` |

## Standard Workflows

### 1. User says: "Import my latest omp session" (or a specific omp session)
1. If the user didn't name a specific session, call `list_sessions(source="omp", cwd="<current_workspace>")` first (if none in current workspace, omit `cwd`) or directly call `import_omp_session(session="latest", cwd="<current_workspace>")` when unambiguous.
2. Read the returned handoff context carefully.
3. Briefly summarize (3–6 concise bullets): what was being worked on, key files touched, current status, and next steps — then ask how they want to proceed (unless they already gave a follow-up task).
4. Note the **Full Verbatim Transcript Archive** path included in the handoff; if you need details omitted from the middle of a very large session, call `read_session_turns` or read that archive file.

### 2. User says: "Export this session to omp" / "Move this chat to omp"
1. Call `export_agy_to_omp(session="<current_conversation_id>")` (use the current conversation ID if known, otherwise `"latest"` with `cwd="<current_workspace>"`).
   - Use `mode="full"` by default (writes a native OMP v3 `.jsonl` with mapped tool calls & results).
   - If the user asks for a lighter/text-only handoff or hits provider tool-schema issues, use `mode="compact"` or `mode="conversation"`.
2. Return the created `omp_session_id`, file path, and exact resume command (`cd "<cwd>" && omp -r <id>`).

### 3. Terminal CLI Fallback (`omp-agy`)
Users can also run directly from their shell:
- `omp-agy list [--source omp|agy|all] [--cwd .] [--query TEXT]`
- `omp-agy agy2omp [latest|<id>] [--mode full|compact|conversation] [--open]`
- `omp-agy omp2agy [latest|<id>] [--open | --create | --file-only]`
