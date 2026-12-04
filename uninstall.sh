#!/usr/bin/env bash
set -euo pipefail

SHARE_DIR="${SESSION_BRIDGE_DATA_DIR:-$HOME/.local/share/session-bridge}"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
OMP_AGENT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.omp/agent}"
AGY_CONFIG_DIR="${AGY_CONFIG_DIR:-$HOME/.gemini/config}"
OPENCODE_CONFIG_DIR="${OPENCODE_CONFIG_DIR:-$HOME/.config/opencode}"

rm -f "$BIN_DIR/session-bridge" "$BIN_DIR/session-bridge-mcp" "$BIN_DIR/omp-agy" "$BIN_DIR/omp-agy-mcp"
rm -rf "$AGY_CONFIG_DIR/skills/session-bridge" "$OMP_AGENT_DIR/skills/session-bridge" "$OPENCODE_CONFIG_DIR/skills/session-bridge"

if command -v agy >/dev/null 2>&1; then
    agy mcp remove session-bridge >/dev/null 2>&1 || true
fi

python3 - "$OMP_AGENT_DIR/mcp.json" "$AGY_CONFIG_DIR/mcp_config.json" "$OPENCODE_CONFIG_DIR/opencode.json" <<'PY'
import json, os, sys
for cfg_path in sys.argv[1:]:
    if not os.path.isfile(cfg_path) or os.path.getsize(cfg_path) == 0:
        continue
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        changed = False
        for key in ("mcpServers", "mcp"):
            if isinstance(data.get(key), dict) and "session-bridge" in data[key]:
                del data[key]["session-bridge"]
                changed = True
        if changed:
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
    except Exception:
        pass
PY

rm -rf "$SHARE_DIR" "$HOME/.local/share/omp-agy-bridge"
echo "Uninstalled session-bridge (CLI, MCP registrations, skills, and data directory)."
