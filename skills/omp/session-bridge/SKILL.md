---
name: session-bridge
description: >-
  Import and export sessions bidirectionally between oh-my-pi (omp) and
  Antigravity (agy). Use when the user asks to import an agy session into omp,
  export the current or another omp session to agy, list agy/omp sessions,
  or continue work from agy inside omp (or vice versa).
---

# OMP <-> AGY Session Bridge

Use the `session-bridge` MCP server tools (or the `omp-agy` CLI) to move sessions seamlessly between **oh-my-pi (`omp`)** and **Antigravity (`agy`)**.

## MCP Tools (`session-bridge`)

| User intent | Tool to call | Key parameters |
|---|---|---|
| Show available sessions | `list_sessions` | `source: "agy" \| "omp" \| "all"`, `cwd`, `query`, `limit` |
| Pull an AGY conversation into **this** OMP session | `import_agy_session` | `session` (`"latest"`, ID prefix, or title query), `cwd` (current workspace), `max_chars` (default `60000`), `include_tools` |
| Convert an AGY conversation into a standalone resumable OMP session | `export_agy_to_omp` | `session`, `cwd`, `mode` (`"full"` \| `"compact"` \| `"conversation"`), `target_cwd`, `title` |
| Export an OMP session into a saved AGY conversation | `export_omp_to_agy` | `session` (`"latest"` or ID), `cwd`, `create_conversation: true`, `model` |
| Inspect older turns of a large session | `read_session_turns` | `source: "agy" \| "omp"`, `session`, `start_turn`, `limit` |

## Standard Workflows

### 1. User says: "Import my latest agy session" (into this OMP chat)
1. Call `import_agy_session(session="latest", cwd="<current_workspace>")` (or `list_sessions(source="agy")` first if the user wants to pick one).
2. Read the returned handoff context carefully.
3. Summarize in 3–6 concise bullets: what was done in AGY, key files touched, current status, and next steps — then proceed with the user's request.
4. If the user instead wants to *re-open* the AGY session as a clean standalone native OMP session, call `export_agy_to_omp` and give them the `omp -r <id>` command.

### 2. User says: "Export this session to agy" / "Move this chat to agy"
1. Call `export_omp_to_agy(session="latest", cwd="<current_workspace>", create_conversation=True)`.
   - If they just want a fast handoff file to launch interactively without waiting for a seed turn, pass `create_conversation=False` and give them the `launch_command` (or tell them to run `omp-agy omp2agy latest --open`).
2. Return the new AGY conversation ID (`agy -r <id>`) and the full archive path.

### 3. Terminal CLI (`omp-agy`)
Users can also run directly from their shell:
- `omp-agy list [--source omp|agy|all] [--cwd .] [--query TEXT]`
- `omp-agy agy2omp [latest|<id>] [--mode full|compact|conversation] [--open]`
- `omp-agy omp2agy [latest|<id>] [--open | --create | --file-only]`
