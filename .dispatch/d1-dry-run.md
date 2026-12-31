# 任务：把 `version_bump.py --dry-run` 修成真正的 dry-run

仓库 `/root/Maieutor`（分支 `release/safe-emrank-rag-fallback`，HEAD `b040880`）。

## 现状（实测，不是猜测）
- `scripts/version_bump.py:275` 有 `if dry_run:` 分支打印 JSON，但**前面已经落盘**：`__version__`、`CHANGELOG.md`、`release-manifest/latest.json`、多份 `release-notes-vX.md` 都被真改过，实测把 `__version__` 从 2.9.x 推高并生成文件，事后要手工 `git checkout` 回滚。
- `--dry-run` 与 `bump` 之外的子命令（`show`、`--notes-from-commits`）行为不能变。

## 要做的
1. 让 `bump ... --dry-run` **零写盘**：所有改动先在内存里算好（每个文件的 old/new 文本 + diff 摘要），只在打印时输出 JSON（保留现有 `{"dry_run": true, ...}` 字段，另加 `files[]`：`{path, action: "create|modify", bytes_before, bytes_after}`）。不许调用任何 `write_text` / `open(..., "w")` / `mkdir`（release-notes 目录也不要创建）。
2. 非 dry-run 路径行为保持不变（版本号同步 10 处、CHANGELOG、manifest、release notes 一致）。
3. 补测试，放在 `backend/tests/test_version_management.py`（沿用该文件已有的 fixture 风格）：
   - `--dry-run` 之后：`__version__` 原值不变、`CHANGELOG.md` 与 `release-manifest/latest.json` 字节级不变、仓库里不新增 `release-notes-*.md`；
   - 返回值里 `dry_run=true` 且 `files` 至少含 `backend/app/__init__.py`；
   - 真 bump（在 tmp 拷贝出来的仓库副本里跑，别污染工作区）仍然把 10 处改一致。
4. 测试里所有路径用 `tmp_path` 复制的最小仓库，**绝对不要**在 `/root/Maieutor` 原地跑真 bump。

## 验收（必须真跑，贴原始输出尾部）
```
cd /root/Maieutor/backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL \
  /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_version_management.py
```
外加一次手工实证：
```
cd /root/Maieutor && git status --porcelain | wc -l   # 应为 0（不含 .dispatch/）
python3 scripts/version_bump.py bump patch --dry-run | tail -20
git status --porcelain | wc -l                        # 必须仍为 0
python3 scripts/version_bump.py show | grep -E '"version"|consistent'
```

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase / clean`，禁止 `docker`，禁止读或改 `.env`。
- 禁止改 `backend/app/__init__.py` 的版本号（它必须保持 2.9.2）。
- 只碰这两个文件：`scripts/version_bump.py`、`backend/tests/test_version_management.py`。
- 报告里写清楚：改了哪几段、测试几条、`git status` 前后计数。
