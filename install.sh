#!/usr/bin/env bash
set -euo pipefail

# Portable installer for session-bridge:
#   - Installs core scripts to ~/.local/share/session-bridge
#   - Installs CLI wrappers `session-bridge` and `session-bridge-mcp` to ~/.local/bin
#     (plus backwards-compatible symlink `omp-agy -> session-bridge`)
#   - Registers the `session-bridge` stdio MCP server in AGY, OMP, and OpenCode
#   - Installs global `session-bridge` skills for AGY, OMP, and OpenCode

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SHARE_DIR="${SESSION_BRIDGE_DATA_DIR:-$HOME/.local/share/session-bridge}"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
OMP_AGENT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.omp/agent}"
AGY_CONFIG_DIR="${AGY_CONFIG_DIR:-$HOME/.gemini/config}"
OPENCODE_CONFIG_DIR="${OPENCODE_CONFIG_DIR:-$HOME/.config/opencode}"

mkdir -p "$SHARE_DIR/exports" "$BIN_DIR"

cp "$REPO_DIR/src/session_bridge/bridge.py" "$SHARE_DIR/bridge.py"
cp "$REPO_DIR/src/session_bridge/mcp_server.py" "$SHARE_DIR/mcp_server.py"
chmod +x "$SHARE_DIR/bridge.py" "$SHARE_DIR/mcp_server.py"

cat > "$BIN_DIR/session-bridge" <<EOF
#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.path.expanduser("${SHARE_DIR}"))
from bridge import main
if __name__ == "__main__":
    raise SystemExit(main())
EOF
chmod +x "$BIN_DIR/session-bridge"

cat > "$BIN_DIR/session-bridge-mcp" <<EOF
#!/usr/bin/env python3
import os, sys
sys.path.insert(0, os.path.expanduser("${SHARE_DIR}"))
from mcp_server import main
if __name__ == "__main__":
    raise SystemExit(main())
EOF
chmod +x "$BIN_DIR/session-bridge-mcp"

# Backwards-compatible CLI alias
ln -sf "$BIN_DIR/session-bridge" "$BIN_DIR/omp-agy"
rm -f "$BIN_DIR/omp-agy-mcp"

echo "Installed CLI -> $BIN_DIR/session-bridge (alias: $BIN_DIR/omp-agy)"
echo "Installed MCP -> $SHARE_DIR/mcp_server.py"

# 1. Install skills in AGY, OMP, and OpenCode
mkdir -p "$AGY_CONFIG_DIR/skills/session-bridge"
cp "$REPO_DIR/skills/agy/session-bridge/SKILL.md" "$AGY_CONFIG_DIR/skills/session-bridge/SKILL.md"
echo "Installed AGY skill -> $AGY_CONFIG_DIR/skills/session-bridge/SKILL.md"

mkdir -p "$OMP_AGENT_DIR/skills/session-bridge"
cp "$REPO_DIR/skills/omp/session-bridge/SKILL.md" "$OMP_AGENT_DIR/skills/session-bridge/SKILL.md"
echo "Installed OMP skill -> $OMP_AGENT_DIR/skills/session-bridge/SKILL.md"

if [ -d "$OPENCODE_CONFIG_DIR" ] || command -v opencode >/dev/null 2>&1 || [ -x "$HOME/.opencode/bin/opencode" ]; then
    mkdir -p "$OPENCODE_CONFIG_DIR/skills/session-bridge"
    cp "$REPO_DIR/skills/opencode/session-bridge/SKILL.md" "$OPENCODE_CONFIG_DIR/skills/session-bridge/SKILL.md"
    echo "Installed OpenCode skill -> $OPENCODE_CONFIG_DIR/skills/session-bridge/SKILL.md"
fi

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

# 4. Register MCP server in OpenCode (~/.config/opencode/opencode.json) if present
if [ -d "$OPENCODE_CONFIG_DIR" ] || command -v opencode >/dev/null 2>&1 || [ -x "$HOME/.opencode/bin/opencode" ]; then
    python3 - "$OPENCODE_CONFIG_DIR/opencode.json" "$SHARE_DIR/mcp_server.py" <<'PY'
import json, os, sys
cfg_path, srv_path = sys.argv[1], sys.argv[2]
os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
data = {}
if os.path.isfile(cfg_path) and os.path.getsize(cfg_path) > 0:
    with open(cfg_path, "r", encoding="utf-8") as f:
        data = json.load(f)
data.setdefault("mcp", {})["session-bridge"] = {
    "type": "local",
    "command": ["python3", srv_path],
    "enabled": True,
}
with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
PY
    echo "Registered MCP server 'session-bridge' in $OPENCODE_CONFIG_DIR/opencode.json"
fi

echo ""
echo "Done! Ensure $BIN_DIR is in your PATH, then restart/reload agy, omp, or opencode."
echo "Quick test: session-bridge list"
