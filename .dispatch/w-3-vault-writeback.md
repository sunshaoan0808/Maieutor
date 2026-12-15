# w-3 后端：知识 Wiki 增量回写 Obsidian Vault

**工具硬约束：只有 `shell` / `edit` / `write` / `tree` 等工具；禁止调用 `bash`、`read`（会报错）。读文件用 `shell` 执行 `sed -n`/`cat`，改文件用 `write`/`edit`。**

仓库：`/root/Maieutor`。先读 `backend/app/services/knowledge_wiki_service.py`、`backend/app/services/obsidian_sync_service.py`（`validate_vault_path`）、`backend/app/routers/obsidian_import.py`（capabilities/is_local_request 用法）、`backend/tests/test_obsidian_vault_sync.py`。

## 只改这些文件

- 新增 `backend/app/services/knowledge_wiki_vault.py`
- 新增 `backend/app/routers/knowledge_wiki_vault.py`
- 新增 `backend/tests/test_knowledge_wiki_vault.py`
- 修改 `backend/app/main.py`：只允许 import 并 include 新 router

其他文件一律不动（不要改 `knowledge_wiki_service.py`、`account_export.py`、`routers/account.py`、前端、迁移、issues.md）。禁止 git/docker/生产数据库；禁止打印 token；只改本目录。

## 服务契约

`backend/app/services/knowledge_wiki_vault.py`：

```python
class KnowledgeWikiVaultError(ValueError): ...

async def sync_wiki_vault(
    db: AsyncSession, user_id: int, vault_path: str, *,
    local_request: bool, subdir: str = "Maieutor-Wiki",
    dry_run: bool = False,
) -> dict
```

- 用 `validate_vault_path(vault_path, local_request=local_request)` 校验 vault 根目录；不存在/非目录报 `KnowledgeWikiVaultError`。
- `subdir` 必须是**单个安全目录名**：非空、≤80 字符、不允许 `/`、`\`、`..`、`.`、NUL、首字符 `.`；否则 `KnowledgeWikiVaultError`。目标目录 = `vault / subdir`，所有写入路径 resolve 后必须仍在目标目录内。
- 用 `KnowledgeWikiBuilder(db, user_id)`，`await builder.build()` 后取 `builder.files`（包含 `index.md`、`materials/...`、`chapters/...`、`notes/...`、`review/...`、`manifest.json`，全部是 `dict[str, bytes]`）。
- 逐文件对比目标目录里已有文件字节/SHA-256：不存在且需写 → `created`；存在但内容不同 → `updated`；内容相同 → `skipped`。
- `dry_run=True` 不创建目录、不写任何文件，只返回将发生的动作。
- 写入必须原子（同目录临时文件 + `os.replace`），自动建父目录；拒绝写 symlink 目标或路径逃逸（报错）。
- 不删除任何已有文件；若目标目录里有旧文件不在本次 `files` 中，只统计 `stale` 数量（或列表），不删除。不要碰用户 vault 中其他目录/文件。
- 返回 JSON 可序列化 dict，至少：
  `{"vault_dir": "<目标目录相对/展示路径>", "dry_run": bool, "created": int, "updated": int, "skipped": int, "stale": int}`
  可再加 `files` 明细但不要含绝对敏感信息；`vault_dir` 用 `str(target)`。

## 路由契约

`backend/app/routers/knowledge_wiki_vault.py`，在 `main.py` include 为：

```python
from app.routers import knowledge_wiki_vault
app.include_router(knowledge_wiki_vault.router, prefix="/api/knowledge-wiki", tags=["知识 Wiki"])
```

- `router = APIRouter()`；`POST /vault-sync`，需登录 `get_current_user`，body：
  `vault_path: str`（1–512）、`subdir: str = "Maieutor-Wiki"`、`dry_run: bool = False`。
- `local_request=is_local_request(request)`（从现有实现找正确 import）；调 `sync_wiki_vault`。
- `KnowledgeWikiVaultError` → HTTP 400（detail 用 `redact_sensitive_text` 或直接安全文本）。
- 必须用当前用户 id，不能接受 body 里的 user_id。

## 测试必须覆盖

用现有测试 fixture/client 风格（真实 FastAPI TestClient 或服务级测试均可；不要依赖生产库）：

1. 首次同步：文件真实写入临时 vault，数量正确，manifest 存在且 sha256 对得上。
2. 第二次同步：全部 `skipped`，文件 mtime/内容不变（至少字节不变）。
3. 改一条 note 后第三次同步：仅相应文件 `updated`（和 manifest），其余 `skipped`。
4. `dry_run=True`：不创建目录/文件，返回预期 created。
5. `subdir="../evil"`、`subdir="a/b"`、绝对路径等被拒（HTTP 400 或服务 `KnowledgeWikiVaultError`）。
6. 目标目录里放一个旧文件，同步后它仍存在（不删除），`stale >= 1`。
7. 未登录请求 401（如走 API）。

## 验收（真实执行并贴最后输出）

```bash
cd /root/Maieutor/backend
/root/.venvs/maeutor-m1/bin/python -m pytest tests/test_knowledge_wiki_vault.py tests/test_knowledge_wiki.py tests/test_obsidian_vault_sync.py -q
```

最后报告：修改/新增文件、pytest 通过数、遇到的设计取舍（简短）。
