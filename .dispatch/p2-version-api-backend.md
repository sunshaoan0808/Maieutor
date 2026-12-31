# 任务：CB-P2-1 壳版本接口 + 发版文案流水线（后端 / 脚本切片）

仓库：`/root/Maieutor`。你只改 `backend/` 和 `scripts/`，不碰 `frontend/`，不碰 `/root/maieutor-thin`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase / merge`；禁止 `docker`；禁止读 `.env` 或打印任何密钥。
- 只改与本任务相关的文件，不重构无关代码，不动已有测试的既有断言。
- 必须真跑测试并把命令与输出贴进最终报告，不接受"已实现"自述。

## 现状
- `release-manifest/latest.json` 字段：`latest_version` / `release_notes` / `release_page` / `published_at` / `downloads.{windows,...}`。
- `scripts/version_bump.py` 已有 `bump(target, notes, repo, dry_run)`，会写 9 处版本号 + release-manifest，`notes` 缺省时沿用旧文案（这就是 2.8.0 文案还是上一版的原因）。
- `backend/app/__init__.py::__version__` 是版本唯一事实源。

## 任务 1：新增 `GET /api/app/version?platform=android`（公开，无需登录）
- 新建 `backend/app/routers/app_version.py`，在 `backend/app/main.py` 用现有 router 注册风格挂载，前缀 `/api/app`。
- 响应模型（pydantic）：
  - `platform`: `"android"`（暂时只支持 android）
  - `version`: 取 `release-manifest/latest.json` 的 `latest_version`，读不到则回退 `app.__version__`
  - `version_code`: semver → `major*10000 + minor*100 + patch`（`2.8.0` → `20800`），非标准 semver 回退 `0`
  - `min_supported_version_code`: `0`（占位常量，集中在一个模块级常量方便以后改）
  - `download_url`: 优先 `downloads.android`，没有则用 `release_page`
  - `notes`: `release_notes`（空则空串）
  - `published_at`: `published_at`（缺则 null）
- 清单文件按项目相对路径定位（用 `Path(__file__).resolve().parents[...]` 或已有 settings/ROOT 风格，**不要硬编码 `/root/Maieutor`**），文件缺失或 JSON 坏掉不得 500，走回退值。
- `platform` 非 `android` → 422（用 `Literal["android"]` 或显式校验）。
- 新增 `backend/tests/test_app_version.py`：至少覆盖 200 正常、`version_code=20800`、未知 platform → 422、清单缺失时回退不报错、无需认证即可访问。

## 任务 2：`scripts/version_bump.py` 发版文案自动生成
- 新增参数 `--notes-from-commits`（布尔）：给了就忽略 `--notes`，从 `git log`（`https://github.com/sunshaoan0808/Maieutor` 仓库内，用 `git log --no-merges --pretty=%s <上一个版本提交>..HEAD`）取提交主题，拼成一句话摘要：
  - 去掉 `chore(release)` 自身提交；
  - 保留前 3 条主题、用 `；` 连接，总长截断到 120 字，超出加 `…`；
  - `git` 调用失败时回退到旧的 `release_notes`，不抛异常。
- 写入 manifest 时 `release_notes` 用生成结果。
- 新增/扩展 `backend/tests/test_version_management.py` 或新建 `backend/tests/test_release_notes.py`（二选一，别重复造）：用 monkeypatch 假 `subprocess` 验证"过滤 chore(release)、取 3 条、截断 120 字、失败回退"。

## 交付
- 跑：`cd /root/Maieutor/backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_app_version.py tests/test_version_management.py`（如新建了 test_release_notes.py 一并跑）
- 跑：`cd /root/Maieutor && /root/.venvs/maieutor-m1/bin/python scripts/version_bump.py check` 确认版本一致性检查仍通过
- 报告：改了哪些文件、每个测试文件的 passed 数、`version_bump.py check` 的原始输出尾部 3 行。
