# session-bridge

Zero-dependency Python 3 CLI, stdio MCP server, and Agent Skills for **3-way session migration** across:

- **oh-my-pi (`omp`)** — native v3 `.jsonl` session trees
- **Google Antigravity CLI (`agy`)** — transcripts + saved conversations / handoffs
- **OpenCode v2 (`opencode`)** — native v2 SQLite (`opencode.db`) & `opencode session import`

No external `pip` dependencies — pure Python 3 standard library.

---

## Install

```bash
git clone https://github.com/Mahyardana/session-bridge.git
cd session-bridge
./install.sh
```

`install.sh`:
1. Installs `bridge.py` and `mcp_server.py` to `~/.local/share/session-bridge`
2. Installs CLI commands `session-bridge` and `session-bridge-mcp` to `~/.local/bin` *(plus a backwards-compatible `omp-agy` symlink)*
3. Registers the `session-bridge` stdio MCP server in **AGY**, **OMP**, and **OpenCode**
4. Installs matching `SKILL.md` files for **AGY**, **OMP**, and **OpenCode**

To uninstall: `./uninstall.sh`.

---

## CLI Usage (`session-bridge`)

```bash
# List sessions across all 3 agents (newest first)
session-bridge list
session-bridge list --source opencode --cwd .

# Preview turns from any session
session-bridge show omp latest
session-bridge show opencode latest --limit 20

# OMP <-> OpenCode v2
session-bridge omp2opencode <id|latest> [--mode full|compact|conversation] [--all-history] [--open]
session-bridge opencode2omp <id|latest> [--mode full|compact|conversation] [--open]

# AGY <-> OpenCode v2
session-bridge agy2opencode <id|latest> [--mode full|compact|conversation] [--open]
session-bridge opencode2agy <id|latest> [--open | --create | --file-only]

# AGY <-> OMP
session-bridge agy2omp <id|latest> [--mode full|compact|conversation] [--open]
session-bridge omp2agy <id|latest> [--open | --create | --file-only]
```

*(Short aliases: `omp2oc`, `agy2oc`, `oc2omp`, `oc2agy`, `to-omp`, `to-agy`.)*

---

## MCP Tools (`session-bridge`)

Works natively inside **AGY**, **OMP**, and **OpenCode**:

- `list_sessions` (`source: "all" | "omp" | "agy" | "opencode"`)
- `import_omp_session` / `import_agy_session` / `import_opencode_session` — pull a budget-aware handoff directly into your active chat (while archiving the full verbatim transcript to disk)
- `export_omp_to_opencode` / `export_agy_to_opencode` — convert & import directly into OpenCode v2 (`opencode -s <id>`)
- `export_agy_to_omp` / `export_opencode_to_omp` — convert to a native resumable OMP v3 `.jsonl` (`omp -r <id>`)
- `export_omp_to_agy` / `export_opencode_to_agy` — export archive + handoff / saved AGY conversation (`agy -r <id>`)
- `read_session_turns` — paginate through any session turn-by-turn

---

## Key Details

- **OMP v3 branch & compaction aware:** Walks OMP's `id`/`parentId` DAG along the active branch, respects `compaction` boundaries (pass `--all-history` to include older history) and `context_edit` prunes, and automatically sets `model_change` from `~/.omp/agent/config.yml` so `omp -r <id>` restores cleanly.
- **Native OpenCode v2.4+ support:** Reads both `session_message.data.content` and `session_part` rows from `~/.local/share/opencode/opencode.db`, and emits native OpenCode v2 JSON (`Session.Message.User`, `Assistant` with paired `tool`/`reasoning`/`text`, `Compaction.Completed`, and `Idle`) imported cleanly via `opencode session import`.
- **1:1 tool call pairing:** Guarantees every assistant tool call has a paired result across conversions so strict LLM providers never reject resumed sessions.

---

## Testing

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT
