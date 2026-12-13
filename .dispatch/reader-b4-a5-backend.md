# 任务 READER-B4/A5：EPUB 原文件直读 + 整页灰底治理

## 现状（已核实，别重复调研）

- `backend/app/routers/materials.py` 已有素材读取接口（形如 `GET /api/materials/{id}/assets/{path}`，返回图片/文本，鉴权走当前用户 + 材料权限）。
- 上传链路把原件与抽取文本分开存：`app/utils/file_extract.py` 有 `_extract_epub`（只抽纯文本，排版与图片丢失）。**你要先核实原件是否落盘**：`grep -rn "ALLOWED_EXTENSIONS\|save_upload\|shutil.copy\|write_bytes" backend/app/routers/materials.py backend/app/services/*.py | head -30`，把结论写进你的最终报告第一段，再动手。
- `backend/app/services/scan_page_enhance.py` 现有链路：背景除法（全局分位）+ 3×3 中值 + unsharp。**没有分块背景**。
- 已知病图：`material 9` 的 `p32_img2`，整页灰底，脏像素 `30.28% → 26.66%`（全局软 levels 治不了大范围渐变灰底）。
- 测试环境：容器内无 pytest，用宿主 `/root/.venvs/maieutor-m1/bin/python -m pytest`。

## 要做的（两件事，别扩大）

### B4 EPUB 原文件直读（后端）
- 目标契约：`GET /api/materials/{material_id}/file` → 返回材料**原始文件**字节流，EPUB 时 `Content-Type: application/epub+zip`，图片/PDF 时按扩展名给正确 MIME；`Content-Disposition: inline`。
- 鉴权必须与现有素材读接口一致：非本人材料、无权限、文件不存在分别返回 `403/404`，**不得**返回 500；未登录返回 401。
- 若原件没有落盘（只有抽取文本），则补落盘：上传时把原件保存在 `uploads/materials/{material_id}/source.<ext>`（沿用现有多租户目录规范，先读代码确认命名），并给出**存量材料**的处理策略（重传提示或后台回填脚本，二选一并说明取舍）；此情况下必须同时给出 Alembic 迁移或标记字段方案。
- 支持 Range 请求（阅读器可能分段取），不支持时明确返回 `Accept-Ranges: none`。
- 新增测试 `backend/tests/test_material_file_endpoint.py`：owner 200 + 正确 MIME、他人 403、不存在 404、未登录 401。

### A5 整页灰底：分块 85 分位背景除法
- 只改 `backend/app/services/scan_page_enhance.py`，新增函数 `block_background_normalize(img, block=32, q=85)`：
  - 先缩小 4× 求 32×32 分块 85 分位，得到粗背景网格；
  - 用 `np.interp` 或 PIL `resize(BILINEAR)` 放大回原尺寸作为背景图；
  - `out = clip(img / (bg/255 + eps))`，再走现有 3×3 中值与 unsharp。
- 启用条件：`halo_ratio > 0.5` **且** `background_spread < 阈值`（阈值用现有指标函数算，写进 docstring：为什么是这个值）。不满足时保持现有全局路径，行为必须逐字节可复现（给回归测试）。
- 新增测试 `backend/tests/test_scan_page_block_bg.py`：合成一张"白纸 + 左上角到右下角线性灰渐变 + 一行黑字"的图，断言处理后四角灰度 ≥ 245 且黑字区域对比度不降；再断言"条件不满足时输出与旧函数完全一致"。

## 约束

- 只改：`backend/app/routers/materials.py`（或新增 `backend/app/routers/material_files.py`）、`backend/app/services/scan_page_enhance.py`、新增两个测试文件、必要时一个 Alembic 迁移。
- **禁 docker**（容器侧验证由主 agent 做）、**禁 git commit/push/reset**、禁改 `figure_enhance.py`、禁改前端、禁改 requirements/Dockerfile。
- 不许把 OCR 链路整体重写；只加分支。

## 验收（必须贴真实输出）

1. `/root/.venvs/maieutor-m1/bin/python -m pytest backend/tests/test_material_file_endpoint.py backend/tests/test_scan_page_block_bg.py -q` 全绿。
2. 回归：`/root/.venvs/maieutor-m1/bin/python -m pytest backend/tests/ -q -k "pdf or material or scan"` 不得比改动前多红（先跑一次记录基线）。
3. 真实图验证：写一个 30 行内的一次性脚本（不要进仓库），读宿主
   `/var/lib/docker/volumes/maieutor_uploads/_data/material_assets/9/pdf_images/p32_img2.png`
   与备份 `/var/lib/docker/volumes/maieutor_uploads/_data/material_asset_backups/9/p32_img2.png`，
   输出处理前后脏像素比例（沿用 `figure_enhance._metrics` 的口径），期望 ≤10%。
4. 最终输出：原件是否落盘的核实结论、改动文件清单、上述命令完整输出、p32_img2 前后数字。
