#!/usr/bin/env bash
set -eu
systemctl stop mnemox-mcp-poc.service >/dev/null 2>&1 || true
systemctl stop mnemox-mcp-web.service >/dev/null 2>&1 || true
systemctl reset-failed mnemox-mcp-poc.service >/dev/null 2>&1 || true
systemctl reset-failed mnemox-mcp-web.service >/dev/null 2>&1 || true
docker rm -f mnemox-mcp-poc-tunnel >/dev/null 2>&1 || true
docker rm -f mnemox-mcp-web-tunnel >/dev/null 2>&1 || true
rm -f /tmp/mnemox-mcp-poc.sqlite3 /tmp/mnemox-mcp-poc-live.log /tmp/mnemox-mcp-poc.pid
printf '%s\n' 'Maieutor MCP PoC, native PoC web, tunnels, and disposable database removed.'
