---
name: session-bridge
description: >-
  Import and export sessions across Antigravity (agy), oh-my-pi (omp), and
  OpenCode v2 (opencode). Use when the user asks to move, import, export, or
  list sessions across agy, omp, and opencode.
---

# 3-Way Session Bridge (OMP <-> AGY <-> OpenCode v2)

Use the `session-bridge` MCP server tools (or the `session-bridge` CLI) to move sessions seamlessly between **oh-my-pi (`omp`)**, **Antigravity (`agy`)**, and **OpenCode v2 (`opencode`)**.

## MCP Tools (`session-bridge`)

| User intent | Tool to call | Key parameters |
|---|---|---|
| List saved sessions across any/all agents | `list_sessions` | `source: "all" \| "omp" \| "agy" \| "opencode"`, `cwd`, `query`, `limit` |
| Pull an OMP session into current chat | `import_omp_session` | `session` (`"latest"`, ID prefix, path, title), `cwd`, `max_chars`, `include_tools` |
| Pull an AGY conversation into current chat | `import_agy_session` | `session`, `cwd`, `max_chars`, `include_tools` |
| Pull an OpenCode v2 session into current chat | `import_opencode_session` | `session`, `cwd`, `max_chars`, `include_tools`, `respect_compaction` |
| Convert OMP -> native OpenCode v2 session | `export_omp_to_opencode` | `session`, `cwd`, `target_cwd`, `mode`, `respect_compaction`, `title` |
| Convert AGY -> native OpenCode v2 session | `export_agy_to_opencode` | `session`, `cwd`, `target_cwd`, `mode`, `title` |
| Convert AGY -> native OMP session | `export_agy_to_omp` | `session`, `cwd`, `target_cwd`, `mode`, `title` |
| Convert OpenCode v2 -> native OMP session | `export_opencode_to_omp` | `session`, `cwd`, `target_cwd`, `mode`, `respect_compaction`, `title` |
| Export OMP -> AGY conversation/handoff | `export_omp_to_agy` | `session`, `cwd`, `create_conversation`, `model` |
| Export OpenCode v2 -> AGY conversation/handoff | `export_opencode_to_agy` | `session`, `cwd`, `create_conversation`, `model` |
| Paginate any session turn-by-turn | `read_session_turns` | `source: "omp" \| "agy" \| "opencode"`, `session`, `start_turn`, `limit` |

## Terminal CLI (`session-bridge`)
- `session-bridge list [--source all|omp|agy|opencode] [--cwd .] [--query TEXT]`
- `session-bridge omp2opencode [latest|<id>] [--mode full|compact|conversation] [--all-history] [--open]`
- `session-bridge agy2opencode [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge opencode2omp [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge opencode2agy [latest|<id>] [--open | --create | --file-only]`
- `session-bridge agy2omp [latest|<id>] [--mode full|compact|conversation] [--open]`
- `session-bridge omp2agy [latest|<id>] [--open | --create | --file-only]`
