# 任务：本地快速验证脚本 `scripts/verify_fast.py`

仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`。

## 背景
现有 CI（`.github/workflows/ci.yml`）已覆盖全量后端/前端/迁移/契约，但本地没有“改哪几处就快速跑对应测试”的入口。请补一个本地快速门禁，不修改 CI 和业务代码。

## 只允许改这些文件
- `scripts/verify_fast.py`（新建）
- `scripts/test_verify_fast.py`（新建）

仓库已有 7 个未提交的“深度讲解”改动，严禁改动：
`backend/app/services/lesson_tutor_ai.py`、`backend/app/schemas/lesson.py`、`backend/app/services/lesson_tutor_service.py`、`frontend/src/features/lesson/lessonTutorApi.ts`、`frontend/src/features/lesson/LessonTutorCard.tsx`、`frontend/src/features/lesson/LessonTutorCard.module.css`、`backend/tests/test_lesson_tutor.py`。

禁止修改白名单外任何文件；禁止 git commit/push/reset/checkout/stash/rebase；禁止 docker；禁止读取 `.env*` 或密钥文件；禁止连接生产数据库；不要调用外部模型。

## 脚本契约
`python3 scripts/verify_fast.py` 在仓库根目录运行（脚本自身用 `Path(__file__).resolve().parents[1]` 定位仓库，允许从任意目录启动）。
参数：
- `--base <ref>`：默认 `HEAD`，用于 `git diff --name-only <base>`。
- `--paths <p1,p2,...>`：可重复/可逗号分隔，直接指定变更路径，便于测试和 CI 调用；显式给出时不要依赖 git。
- `--dry-run`：只打印选中测试与命令，不执行，退出 0。
- `--no-frontend`：禁止前端检查；`--frontend` 强制前端检查（默认仅当变更含 `frontend/` 下 `src/` 时检查）。
- `--help`。

变更收集：
- 未传 `--paths` 时，用 `git status --porcelain`（含未提交新增/修改，解析重命名/空格路径要稳）+ `git diff --name-only <base>` 并集。
- 无变化时只跑保护测试，不报错。

后端测试选择规则（必须简单可解释，不调用外部服务）：
- **始终**包含保护测试（存在才加）：
  - `tests/test_api_contract_boundary.py`
  - `tests/test_transaction_ownership_architecture.py`
  - `tests/test_api_datetime_contract.py`
  - `tests/test_utc_contract.py`
- 对每个变更的 `backend/app/**/*.py`：取模块/文件名主干，在 `backend/tests/test_*.py` 中按名称片段匹配（例如 `routers/anki.py` → `test_*anki*`；`services/teaching_pack_service.py` → `test_*teaching_pack*`；若文件名是 `foo_service.py` 也尝试 `foo`）。匹配不到时只保留保护测试并打印 warning，不要失败。
- 对 `backend/alembic/versions/` 变更：额外加入 `tests/test_version_management.py`（若存在）并打印需要人工审查迁移链。
- 对 `backend/tests/test_x.py` 自身变更：加入 `tests/test_x.py`。
- 排序去重；绝不选 `tests/test_lesson_tutor.py` 之外被改动但不在匹配范围的奇怪文件？不，规则只按名称，注明即可。

执行：
- 后端用 `/root/.venvs/maieutor-m1/bin/python`（存在时）否则 `sys.executable`；cwd=`backend`；命令 `-m pytest -q -p no:cacheprovider <selected files>`（传相对 backend 的测试路径）。
- 当变更包含 `frontend/src/` 或 `--frontend` 且未传 `--no-frontend` 时，在 `frontend/` 运行 `npx tsc --noEmit`（不跑全量 build/lint，保持快速）；若 `node_modules` 不存在则打印跳过并 warning，不失败（除非 `--frontend` 强制）。
- 打印简洁摘要：变更文件数、选中测试列表、要运行的命令、执行耗时与 exit code。任一子命令失败，脚本最终 exit 非 0。
- 不允许 `shell=True` 拼接不可信输入；用列表形式 subprocess。路径参数必须校验在仓库内合理相对路径（可拒绝绝对路径/`..`）。
- 不自动 git add/commit，不修改文件。

## 测试要求（新建 `scripts/test_verify_fast.py`）
参考 `scripts/test_verify_deployment.py` 的加载方式（importlib 加载 `verify_fast.py`）。至少覆盖：
1. `select_tests` 纯函数：无变更 → 只有保护测试（对不存在的保护文件也要优雅跳过或按真实仓库断言）。
2. `backend/app/routers/anki.py` 选中含 `anki` 的测试；`services/teaching_pack_service.py` 选中 teaching_pack 测试（用伪造测试文件名列表测试纯逻辑，不要依赖尚未存在的测试文件）。
3. 变更路径为 `frontend/src/foo.tsx` 时标记前端检查；`--no-frontend` 时不标记。
4. 无效路径（绝对路径、`..`）被拒绝。
5. 子进程执行层用 `--paths backend/tests/test_verify_fast.py --dry-run` 跑通并检查输出，或者用 monkeypatch 验证命令构造。避免在单测里真的触发长时间 pytest。

## 验证并报告
必须实际执行并报告输出/退出码：
```bash
cd /root/Maieutor
python3 -m pytest -q -p no:cacheprovider scripts/test_verify_fast.py
python3 scripts/verify_fast.py --dry-run --paths backend/app/routers/anki.py
python3 scripts/verify_fast.py --dry-run --paths frontend/src/foo.tsx --no-frontend
git diff --check
```
最终只报告：改了哪些文件、命令与通过数/退出码、选择规则偏差、未完成项。不要提交。
