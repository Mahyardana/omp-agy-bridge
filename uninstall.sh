#!/usr/bin/env bash
set -euo pipefail

SHARE_DIR="${OMP_AGY_BRIDGE_DATA_DIR:-$HOME/.local/share/omp-agy-bridge}"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
OMP_AGENT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.omp/agent}"
AGY_CONFIG_DIR="${AGY_CONFIG_DIR:-$HOME/.gemini/config}"

rm -f "$BIN_DIR/omp-agy" "$BIN_DIR/omp-agy-mcp"
rm -rf "$AGY_CONFIG_DIR/skills/session-bridge" "$OMP_AGENT_DIR/skills/session-bridge"

if command -v agy >/dev/null 2>&1; then
    agy mcp remove session-bridge >/dev/null 2>&1 || true
fi

python3 - "$OMP_AGENT_DIR/mcp.json" "$AGY_CONFIG_DIR/mcp_config.json" <<'PY'
import json, os, sys
for cfg_path in sys.argv[1:]:
    if not os.path.isfile(cfg_path) or os.path.getsize(cfg_path) == 0:
        continue
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data.get("mcpServers"), dict) and "session-bridge" in data["mcpServers"]:
            del data["mcpServers"]["session-bridge"]
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
    except Exception:
        pass
PY

rm -rf "$SHARE_DIR"
echo "Uninstalled omp-agy-bridge (CLI, MCP registrations, skills, and data directory)."
