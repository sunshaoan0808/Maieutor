#!/usr/bin/env bash
# Run interactively on YOUR SSH terminal (not in chat or shell history).
# Saves a SiliconFlow credential via the existing server-side encrypted RAG
# settings facility. The API key is passed via STDIN only, never command args.
set -euo pipefail
if [ ! -t 0 ]; then
  echo "Run this script interactively inside your SSH terminal." >&2
  exit 64
fi
repo=$(cd "$(dirname "$0")/.." && pwd)
cd "$repo"
printf 'SiliconFlow API key (input hidden): '
IFS= read -r -s key
printf '\n'
if [ -z "$key" ]; then echo 'Empty key; no changes made.' >&2; exit 1; fi
printf '%s' "$key" | docker exec -i mnemox-backend-1 python -c '
import os,sys
from app.ai.rag_service import load_rag_settings,save_rag_settings,_get_rag_settings_path
key=sys.stdin.read().strip()
if not key.startswith("sk-") or len(key)<24:
    raise SystemExit("Invalid-looking SiliconFlow key; settings left unchanged")
before=load_rag_settings()
before.update({
    "api_key":key,
    "base_url":"https://api.siliconflow.cn/v1",
    "model":"Qwen/Qwen3-Embedding-0.6B",
    "reranker_model":"Qwen/Qwen3-Reranker-0.6B",
})
save_rag_settings(before)
path=_get_rag_settings_path()
os.chmod(path,0o600)
assert key not in path.read_text(encoding="utf-8")
print("SiliconFlow configuration encrypted and saved; no credential printed.")
print("Embedding model: Qwen/Qwen3-Embedding-0.6B")
print("Reranker model: Qwen/Qwen3-Reranker-0.6B")
'
unset key
printf '\nBefore enabling real calls, verify only the dedicated Test account is allowed.\n'
printf 'Then restart the backend and run the synthetic retrieval benchmark.\n'
