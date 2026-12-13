# 任务：扫描件 PDF 上传后自动进 OCR 队列（后端）

仓库 `/root/Maieutor`（分支 `release/safe-emrank-rag-fallback`，HEAD `b040880`）。

## 现象（已核代码）
- `POST /api/materials/upload`（`backend/app/routers/materials.py:930`）落库后走 `material_service` 解析；扫描件 PDF 抽不到文字，`content` 为空、`content_status` 仍是 `extracted` 之类，用户看到空阅读器。
- 仓库里**已有** OCR 能力：`backend/app/services/pdf_ocr_service.py` 的 `start_material_ocr(...)`、`get_ocr_status(...)`，路由在 `backend/app/routers/material_ocr.py`。问题是**上传路径从不触发它**，用户必须手动点「扫描件识别」。
- 端侧壳（`/root/maieutor-thin`）现在抽不到文字就报「扫描件」失败，需要后端先给出「上传原件即可、服务端自动 OCR」的能力。

## 要做的
1. 上传/解析流程补一条确定性判定：文件是 PDF、抽取文本 `len(strip())` 小于阈值（比如 200 字符）、且 `page_count >= 1` → 判定为扫描件。
2. 判定成立时，落库后**自动**调用现有 `start_material_ocr(...)`（不要另写一套 OCR），并把材料的 `content_status` 置为能表达「OCR 队列中」的值（沿用你实际读到的状态枚举，别凭空造新列；若枚举里已有 `pending`/`extracting` 语义值就复用它）。
3. 自动 OCR 起不来（例如渲染依赖缺失、额度/权限异常）时**不能让上传接口 500**：捕获异常，材料正常返回，`content_status` 回落为可重试状态，并把失败原因写日志。
4. 关闭自动 OCR 的开关：环境变量 `MATERIAL_AUTO_OCR_ON_UPLOAD`，默认 `true`；值 `false/0` 时退回今天的行为（只落库不触发）。
5. 幂等：同一材料重复上传/重复解析不得起两个 OCR job（先 `get_ocr_status` 看有没有 running job）。

## 测试（新增 `backend/tests/test_material_auto_ocr.py`）
- 扫描件场景（抽文本为空 + page_count>0）→ 调用了 `start_material_ocr`，返回体 `content_status` 表明 OCR 进行中；
- 正常文字版 PDF → **不**触发 OCR；
- `MATERIAL_AUTO_OCR_ON_UPLOAD=false` → 不触发；
- `start_material_ocr` 抛异常 → 上传仍 2xx，材料可查；
- 已有 running job 时再传 → 不重复起 job。
用 monkeypatch 打桩，不要真的跑 OCR（没有渲染依赖会挂）。

## 验收（真跑，贴输出尾部）
```
cd /root/Maieutor/backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL \
  /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider \
  tests/test_material_auto_ocr.py tests/test_material_image_service_and_upload.py tests/test_parse_queue.py
```
三个文件必须全绿（既有用例不许改断言迁就新逻辑；若既有用例因新逻辑真的不合语义，先在报告里说明再改）。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`，禁止 `docker`，禁止读或改 `.env`。
- 不新增数据库迁移，不加新列。
- 只碰：`backend/app/routers/materials.py`、`backend/app/services/material_service.py`、`backend/app/services/pdf_ocr_service.py`（只在必要时加小函数）、`backend/tests/test_material_auto_ocr.py`（新建）。
- 报告要列：判定阈值、`content_status` 用了哪个值（贴枚举原文）、5 条测试各自的通过情况、pytest 尾部统计。
