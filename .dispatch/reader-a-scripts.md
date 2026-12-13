# 任务 READER-A（A2/A3/A4）：配图批处理脚本健壮性

## 现状（已核实，别重复调研）

- 文件：`backend/scripts/enhance_figure_assets.py`（约 240 行），参数已支持 `--root/--material/--only/--limit/--dry-run/--restore/--force/--include-color`。
- 刚跑完一次全量：`applied 146`（彩色档），161 张备份与现图逐字节全不同，manifest 161 条，数据侧无问题。
- **已知缺陷 1**：容器内 `--restore` 抛 `PermissionError`，因为挂载卷文件属主是 uid `10001`，`docker exec` 默认 root 仍被拒。目前只能宿主侧 `copy2 + chmod 644` 绕过。
- **已知缺陷 2**：`enhance_manifest.json` 曾被两个实例并发写到 187 条（含未落盘记录），后按「备份≠现图」重建为 161 条。现在没有单实例互斥。
- **已知遗留**：`backend/scripts/_qa_token.py`（25 行，签只读 JWT）与 `backend/scripts/_timing_enhance.py`（23 行，单张耗时）是临时 QA 脚本，混在正式 scripts 目录里。
- 这三个文件已 `git add` 入索引保护，**不要 commit**。

## 要做的（三件事，别扩大）

### A2 修 `--restore` 的 PermissionError
- 在 restore 分支：`shutil.copy2` 后显式 `os.chmod(dst, 0o644)`；`PermissionError` 时重试一次（间隔 0.2s），仍失败则收集路径，整轮结束后打印汇总并非零退出。
- 文件 docstring 的用法示例补一行：容器内推荐 `docker exec -u 10001 -w /app ... python -m scripts.enhance_figure_assets --restore --material N`。
- 不要用 `os.chown`（无权限，且会掩盖问题）。

### A3 加单实例锁
- 入口处 `fcntl.flock(fd, LOCK_EX | LOCK_NB)`，锁文件放 `<root>/enhance.lock`（`root` 就是 `--root` 解析后的目录，默认 `uploads/material_assets`）。
- 已被占用时打印 `another instance is running (pid=...)` 并 `sys.exit(2)`；正常结束 `finally` 里解锁并（可选）删除锁文件，删除失败不算错误。
- manifest 只写**本次实际落盘成功**的 key（`applied` 的 key 集合），不要写 `skipped_*`。

### A4 临时 QA 脚本归位
- 新建 `backend/scripts/qa/__init__.py`（空包，带一行模块 docstring）。
- `git mv backend/scripts/_qa_token.py backend/scripts/qa/mint_readonly_token.py`，`git mv backend/scripts/_timing_enhance.py backend/scripts/qa/time_single_figure.py`（用 `git mv` 保留历史；若 git 操作受限就用普通移动，但要说明）。
- 两个文件各加 3 行 docstring：用途、只读保证、仅本地验证；`mint_readonly_token.py` 默认 TTL 从 10 分钟改 **5 分钟**，并 `print` 出过期时间。
- 改完全仓 `grep -rn "_qa_token\|_timing_enhance"` 不得再有旧路径引用（搜到历史文档里的提及可忽略，但要说明是哪一个）。

## 约束

- 只改：`backend/scripts/enhance_figure_assets.py`、新建 `backend/scripts/qa/`、新增 `backend/tests/test_enhance_assets_cli.py`。
- **禁 docker**（容器侧同步与真实 restore 由主 agent 做）、**禁 git commit/push/reset**、禁改 `app/services/*`、禁动 requirements/Dockerfile、禁启动长任务。
- 现有 `backend/tests/test_figure_enhance.py`（11 个用例）一个都不许改或删。

## 验收（必须贴真实输出，不许转述）

1. 新增 `backend/tests/test_enhance_assets_cli.py`，覆盖：
   - 第二个实例拿到 `exit code 2`（用 subprocess 起两个进程，或直接调 `main()` 注入已持有的锁 fd；选能稳定跑的那种）；
   - restore 路径会调用 `os.chmod`（monkeypatch 断言参数 `0o644`）；
   - manifest 只含 `applied` 的 key（造一个 `skipped_done` 的假图，断言不写）。
2. 跑：`/root/.venvs/maieutor-m1/bin/python -m pytest backend/tests/test_enhance_assets_cli.py backend/tests/test_figure_enhance.py -q`
3. 跑：`cd backend && /root/.venvs/maieutor-m1/bin/python -m scripts.enhance_figure_assets --material 9 --dry-run`（dry-run 不得改动任何文件；前后 `git status --porcelain` 的图片路径集合必须不变）。
4. 最终输出：改动文件清单 + 上述两条命令的完整输出 + `grep -rn "_qa_token\|_timing_enhance"` 结果。
