---
name: session-bridge
description: >-
  Import and export sessions across Antigravity (agy), oh-my-pi (omp), and
  OpenCode v2 (opencode). Use when the user asks to import an omp or opencode
  session into agy, export an agy conversation to omp or opencode, list
  omp/agy/opencode sessions, or continue work across agents.
---

# 3-Way Session Bridge (OMP <-> AGY <-> OpenCode v2)

Use the `session-bridge` MCP server tools (or the `session-bridge` CLI) to move sessions seamlessly between **oh-my-pi (`omp`)**, **Antigravity (`agy`)**, and **OpenCode v2 (`opencode`)**.

## MCP Tools (`session-bridge`)

Prefer the MCP tools whenever available — they read `~/.omp/agent/sessions/`, `~/.gemini/antigravity-cli/`, and `~/.local/share/opencode/opencode.db` directly without sandbox issues.

| User intent | Tool to call | Key parameters |
|---|---|---|
| Show available sessions | `list_sessions` | `source: "all" \| "omp" \| "agy" \| "opencode"`, `cwd`, `query`, `limit` |
| Pull an OMP session into **this** AGY conversation | `import_omp_session` | `session` (`"latest"`, ID prefix, path, or title), `cwd`, `max_chars` (default `60000`), `include_tools` |
| Pull an OpenCode v2 session into **this** AGY conversation | `import_opencode_session` | `session`, `cwd`, `max_chars`, `include_tools`, `respect_compaction` |
| Export AGY -> native resumable OMP session | `export_agy_to_omp` | `session` (`"current"`, `"latest"`, or ID), `mode` (`"full"` \| `"compact"` \| `"conversation"`), `target_cwd`, `title` |
| Export AGY -> native OpenCode v2 session | `export_agy_to_opencode` | `session`, `cwd`, `target_cwd`, `mode`, `title`, `model` |
| Export OMP -> native OpenCode v2 session | `export_omp_to_opencode` | `session`, `cwd`, `target_cwd`, `mode`, `respect_compaction`, `title`, `model` |
| Export OpenCode v2 -> native OMP session | `export_opencode_to_omp` | `session`, `cwd`, `target_cwd`, `mode`, `respect_compaction`, `title` |
| Create a new saved AGY conversation from OMP / OpenCode | `export_omp_to_agy` / `export_opencode_to_agy` | `session`, `cwd`, `create_conversation: true`, `model` |
| Inspect older turns of a huge session | `read_session_turns` | `source: "omp" \| "agy" \| "opencode"`, `session`, `start_turn`, `limit` |

## Terminal CLI Fallback (`session-bridge`)
- `session-bridge list [--source all|omp|agy|opencode] [--cwd .] [--query TEXT]`
- `session-bridge omp2opencode [latest|<id>] [--mode full|compact|conversation] [--all-history] [--open]`
- `session-bridge agy2opencode [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge opencode2omp [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge opencode2agy [latest|<id>] [--open | --create | --file-only]`
- `session-bridge agy2omp [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge omp2agy [latest|<id>] [--open | --create | --file-only]`
