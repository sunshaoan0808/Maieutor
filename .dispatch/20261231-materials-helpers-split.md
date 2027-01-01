# 派单：materials.py 切片 1 — 拆出上传/文件校验/压缩包/关键字检索纯辅助簇

工作目录：`/root/dispatch/wt-20261231-materials-split`（git worktree，分支 `dispatch/materials-helpers-split`，基线 `6c97713`）。
目标：`backend/app/routers/materials.py`（2895 行）里前段有一大坨**不依赖 FastAPI 依赖注入、不碰 DB 的纯辅助函数与常量**（行 22–790 左右：扩展名/内容类型/大小限制常量、`_safe_asset_rel_path`、`_material_assets_dir`、`_save_material_asset_bytes`、`_validate_material_asset`、`_actual_image_media_type`、`_format_size_limit`、`_save_upload_with_hash`、`_validate_material_file_signature`、`_keyword_score`、`_keyword_snippet`、`_decode_zip_entry_name`、`_extract_archive_entries_safely` 等）搬到新模块 `backend/app/services/material_upload_helpers.py`。pydantic 模型（MaterialResponse 等）留在原处不动。

## 硬规矩
- 只许改/新增：`backend/app/services/material_upload_helpers.py`（新增）、`backend/app/routers/materials.py`、可选新增 `backend/tests/test_material_upload_helpers.py`。
- 禁止改其它任何文件、禁止 `git` 命令、禁止 `docker`、禁止装依赖。
- 纯搬移：函数体一字不改（只补 import）；不重命名、不重构、不改常量值/默认参数。
- 新模块不得 `from app.routers.materials import ...`（避免循环环）；需要 `settings` 就 `from app.config import settings`。
- 具体搬哪些符号由你先 `grep -rn "materials\." backend/tests backend/app --include=*.py | grep -v "app/routers/materials.py"` 看测试/外部 patch 目标：**被 `patch('app.routers.materials.X')` 的符号留在 materials.py**；其余纯辅助搬走。
- 搬后 `materials.py` 必须保留同名可导入（`from app.services.material_upload_helpers import (...)` 重导出），所有端点内部调用写法不改。

## 自验（必须真实执行，跑完贴尾部汇总）
```bash
cd /root/dispatch/wt-20261231-materials-split/backend
/root/.venvs/maieutor-m1/bin/python -m compileall -q app/routers/materials.py app/services/material_upload_helpers.py
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_material_archive_and_file.py tests/test_material_file_endpoint.py tests/test_material_image_service_and_upload.py tests/test_material_search.py tests/test_material_upload_progress.py tests/test_material_prompt_safety.py
```
（如 `ls tests/test_material*.py` 里存在不相关的慢测试，可只跑与 upload/archive/signature/keyword 相关的并在报告里列出实际跑的清单。）
必须用 `/root/.venvs/maieutor-m1/bin/python`，必须在 `backend/` 下跑。

## 报告格式
1. `wc -l` 前后对比 + 搬走的符号清单
2. `git -C /root/dispatch/wt-20261231-materials-split status --porcelain` 原文
3. compileall + pytest 退出码与 passed/failed/error 汇总
4. 因测试 patch 目标而留在原文件的符号清单
