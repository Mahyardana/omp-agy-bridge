#!/usr/bin/env bash
set -euo pipefail

# Portable installer for omp-agy-bridge:
#   - Installs core scripts to ~/.local/share/omp-agy-bridge
#   - Installs CLI wrappers `omp-agy` and `omp-agy-mcp` to ~/.local/bin
#   - Registers the `session-bridge` stdio MCP server in both AGY and OMP
#   - Installs global `session-bridge` skills for both AGY and OMP

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SHARE_DIR="${OMP_AGY_BRIDGE_DATA_DIR:-$HOME/.local/share/omp-agy-bridge}"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
OMP_AGENT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.omp/agent}"
AGY_CONFIG_DIR="${AGY_CONFIG_DIR:-$HOME/.gemini/config}"

mkdir -p "$SHARE_DIR/exports" "$BIN_DIR"

cp "$REPO_DIR/src/omp_agy_bridge/bridge.py" "$SHARE_DIR/bridge.py"
cp "$REPO_DIR/src/omp_agy_bridge/mcp_server.py" "$SHARE_DIR/mcp_server.py"
chmod +x "$SHARE_DIR/bridge.py" "$SHARE_DIR/mcp_server.py"

cat > "$BIN_DIR/omp-agy" <<EOF
#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.path.expanduser("${SHARE_DIR}"))
from bridge import main
if __name__ == "__main__":
    raise SystemExit(main())
EOF
chmod +x "$BIN_DIR/omp-agy"

cat > "$BIN_DIR/omp-agy-mcp" <<EOF
#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.path.expanduser("${SHARE_DIR}"))
from mcp_server import main
if __name__ == "__main__":
    raise SystemExit(main())
EOF
chmod +x "$BIN_DIR/omp-agy-mcp"

echo "Installed CLI -> $BIN_DIR/omp-agy"
echo "Installed MCP -> $SHARE_DIR/mcp_server.py"

# 1. Install skills in AGY & OMP
mkdir -p "$AGY_CONFIG_DIR/skills/session-bridge"
cp "$REPO_DIR/skills/agy/session-bridge/SKILL.md" "$AGY_CONFIG_DIR/skills/session-bridge/SKILL.md"
echo "Installed AGY skill -> $AGY_CONFIG_DIR/skills/session-bridge/SKILL.md"

mkdir -p "$OMP_AGENT_DIR/skills/session-bridge"
cp "$REPO_DIR/skills/omp/session-bridge/SKILL.md" "$OMP_AGENT_DIR/skills/session-bridge/SKILL.md"
echo "Installed OMP skill -> $OMP_AGENT_DIR/skills/session-bridge/SKILL.md"

# 2. Register MCP server in AGY
if command -v agy >/dev/null 2>&1; then
    agy mcp add session-bridge python3 "$SHARE_DIR/mcp_server.py" >/dev/null
    echo "Registered MCP server 'session-bridge' in AGY (via agy mcp add)"
else
    python3 - "$AGY_CONFIG_DIR/mcp_config.json" "$SHARE_DIR/mcp_server.py" <<'PY'
import json, os, sys
cfg_path, srv_path = sys.argv[1], sys.argv[2]
os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
data = {}
if os.path.isfile(cfg_path) and os.path.getsize(cfg_path) > 0:
    with open(cfg_path, "r", encoding="utf-8") as f:
        data = json.load(f)
data.setdefault("mcpServers", {})["session-bridge"] = {
    "command": "python3",
    "args": [srv_path],
    "disabled": False,
}
with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
PY
    echo "Registered MCP server 'session-bridge' in $AGY_CONFIG_DIR/mcp_config.json"
fi

# 3. Register MCP server in OMP (~/.omp/agent/mcp.json)
python3 - "$OMP_AGENT_DIR/mcp.json" "$SHARE_DIR/mcp_server.py" <<'PY'
import json, os, sys
cfg_path, srv_path = sys.argv[1], sys.argv[2]
os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
data = {}
if os.path.isfile(cfg_path) and os.path.getsize(cfg_path) > 0:
    with open(cfg_path, "r", encoding="utf-8") as f:
        data = json.load(f)
data.setdefault("mcpServers", {})["session-bridge"] = {
    "type": "stdio",
    "command": "python3",
    "args": [srv_path],
}
with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent="\t")
    f.write("\n")
PY
echo "Registered MCP server 'session-bridge' in $OMP_AGENT_DIR/mcp.json"

echo ""
echo "Done! Ensure $BIN_DIR is in your PATH, then restart agy/omp to load the new MCP server & skills."
echo "Quick test: omp-agy list"
