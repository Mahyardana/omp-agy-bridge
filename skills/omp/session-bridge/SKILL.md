---
name: session-bridge
description: >-
  Import and export sessions across oh-my-pi (omp), Antigravity (agy), and
  OpenCode v2 (opencode). Use when the user asks to import an agy or opencode
  session into omp, export an omp session to agy or opencode, list
  omp/agy/opencode sessions, or continue work across agents.
---

# 3-Way Session Bridge (OMP <-> AGY <-> OpenCode v2)

Use the `session-bridge` MCP server tools (or the `session-bridge` CLI) to move sessions seamlessly between **oh-my-pi (`omp`)**, **Antigravity (`agy`)**, and **OpenCode v2 (`opencode`)**.

## MCP Tools (`session-bridge`)

| User intent | Tool to call | Key parameters |
|---|---|---|
| Show available sessions | `list_sessions` | `source: "all" \| "omp" \| "agy" \| "opencode"`, `cwd`, `query`, `limit` |
| Pull an AGY conversation into **this** OMP session | `import_agy_session` | `session`, `cwd`, `max_chars` (default `60000`), `include_tools` |
| Pull an OpenCode v2 session into **this** OMP session | `import_opencode_session` | `session`, `cwd`, `max_chars`, `include_tools`, `respect_compaction` |
| Convert AGY -> standalone resumable OMP session | `export_agy_to_omp` | `session`, `cwd`, `mode` (`"full"` \| `"compact"` \| `"conversation"`), `target_cwd`, `title` |
| Convert OpenCode v2 -> standalone resumable OMP session | `export_opencode_to_omp` | `session`, `cwd`, `mode`, `target_cwd`, `respect_compaction`, `title` |
| Convert OMP -> native OpenCode v2 session | `export_omp_to_opencode` | `session`, `cwd`, `target_cwd`, `mode`, `respect_compaction`, `title`, `model` |
| Export OMP -> saved AGY conversation | `export_omp_to_agy` | `session`, `cwd`, `create_conversation: true`, `model` |
| Inspect older turns of a large session | `read_session_turns` | `source: "omp" \| "agy" \| "opencode"`, `session`, `start_turn`, `limit` |

## Terminal CLI (`session-bridge`)
- `session-bridge list [--source all|omp|agy|opencode] [--cwd .] [--query TEXT]`
- `session-bridge omp2opencode [latest|<id>] [--mode full|compact|conversation] [--all-history] [--open]`
- `session-bridge agy2opencode [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge opencode2omp [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge opencode2agy [latest|<id>] [--open | --create | --file-only]`
- `session-bridge agy2omp [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge omp2agy [latest|<id>] [--open | --create | --file-only]`
