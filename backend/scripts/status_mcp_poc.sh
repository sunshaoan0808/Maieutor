#!/usr/bin/env bash
set -eu
printf '%s\n' '--- MCP PoC service ---'
systemctl is-active mnemox-mcp-poc.service 2>/dev/null || true
printf '%s\n' '--- Native Maieutor PoC web ---'
systemctl is-active mnemox-mcp-web.service 2>/dev/null || true
printf '%s\n' '--- MCP tunnel URL ---'
docker logs mnemox-mcp-poc-tunnel 2>&1 | grep -Eo 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' | tail -n 1 || true
printf '%s\n' '--- Native web tunnel URL ---'
docker logs mnemox-mcp-web-tunnel 2>&1 | grep -Eo 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' | tail -n 1 || true
