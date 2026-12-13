# 任务：把「解析质检报告」搬到手机上（issues.md 存量第 1 条）

## 背景
每次上传/解析 PDF 都会跑 `pdf_health` 体检，报告写进 `materials.extraction_report`（JSON 字符串），
字段形如：
```json
{"verdict":"ok|repair_with_map|clean|scanned",
 "actions":["坏字率 0.00%，在容差内：直接入库", "..."],
 "text":{"chars":249911,"han_chars":300,"rare_chars":0,"rare_ratio":0.0,"map_hits":0,"lexicon":"jieba","samples":[]},
 "pages":{"pages":150,"median_han_per_page":0,"sparse_pages":150,"image_only_pages":2,"image_only_ratio":0.0133},
 "fonts":{"fonts":[{"base_font":"/LMFNIM+TimesNewRomanPSMT","subtype":"/TrueType","ordering":"","has_to_unicode":false,"font_bytes":76472}]}}
```
问题：**只落库，前端/手机端完全看不到**，用户不知道自己的资料解析质量如何。

## 铁律（违反即失败）
- 禁止 `git commit / push / reset / checkout / stash / rebase / merge`；禁止任何 `docker` 命令；禁止读写 `.env`。
- 不改版本号 9 处；不动 `frontend/dist`；不动已有测试断言（只能新增）。
- 必须真跑测试并贴真实输出。

## 后端
1. 新增 `GET /api/materials/{material_id}/extraction-report`（放在 `backend/app/routers/materials.py`）：
   - 复用该文件现有的取资料 + 归属校验写法（`current_user.id`，非本人 404，不存在 404）；
   - `extraction_report` 为空时返回 `{"available": false, "report": null}`，不要 500；
   - 有值则 `json.loads` 后返回 `{"available": true, "report": {...}}`；解析失败也要降级成 `available:false` 并记 warning 日志，不能抛 500。
   - 返回体里补 `title`、`page_count`、`content_status` 方便前端展示。
2. 新增 `backend/tests/test_material_extraction_report.py`：至少 5 条断言
   - 正常返回 available=true 且 report.verdict 正确；
   - 报告为空 → available=false；
   - 报告是坏 JSON → available=false 且不 500；
   - 别人的资料 → 404；
   - 未登录 → 401。
   照抄 `backend/tests/` 里现有 materials 相关测试的 fixture/客户端写法（先读再写，别自创基建）。

## 前端（移动优先）
- 新增 `frontend/src/features/materials/ExtractionReportPanel.tsx`：
  - props：`materialId: number`、`open: boolean`、`onOpenChange`；
  - 用 `@radix-ui/react-dialog`（项目里已有）做成底部抽屉式弹层，移动端 100% 宽、最大 92vh，桌面居中卡片；
  - 内容结构（简洁、一目了然，禁止多层嵌套）：
    - 顶部一行：`verdict` 中文映射（ok=解析良好 / repair_with_map=已按字形映射修复 / clean=已清理 / scanned=扫描件需要 OCR / 其他=未知），带颜色点；
    - 三个数字卡：字数（`text.chars` 千分位）、页数（`pages.pages`）、图像页（`pages.image_only_pages`）；
    - 「建议」列表：逐条 `actions`；
    - 「质量」小表：坏字率（`rare_ratio` 转百分比两位小数）、映射命中（`map_hits`）、稀疏页（`sparse_pages`）、剥离字体数（`fonts.fonts[].has_to_unicode === false` 的数量）；
    - `available=false` 时显示空态文案「这份资料还没有解析报告（可能是文本直接提取，未走 PDF 体检）」。
  - 全部走 `--mx-*` token；按钮/卡片自带底色与字色，明暗两套都可读；412px 宽不横向溢出。
- 新增 `frontend/src/features/materials/ExtractionReportPanel.test.tsx`：≥6 条断言（正常渲染数字、verdict 中文映射、
  空态、坏 JSON 兜底、关闭回调、字体数计算）。
- 修改 `frontend/src/features/materials/MaterialReader.tsx`（只改必要处）：在资料头部/工具栏加一个「解析质检」
  入口（图标 + 文字，仅当 `file_type` 是 pdf 时显示；若拿不到 file_type 就一律显示），点击打开上面这个面板。
  注意保持现有布局与响应式，不要新增一级 tab、不要把入口塞进二级菜单。
- 若 `frontend/src/services/` 下已有 materials API 客户端，在那里加方法；没有就新建 `materialReportApi.ts`。

## 验收（必须贴真实输出）
1. `cd backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_material_extraction_report.py` → 贴 `N passed`。
2. 回归：`... -m pytest -q -p no:cacheprovider tests/test_material_extraction_report.py tests/` 里与 materials 相关的既有测试文件（你从目录里挑 3 个最相关）→ 全绿。
3. `cd frontend && npx tsc --noEmit -p tsconfig.json` → exit 0。
4. `cd frontend && npx vitest run src/features/materials/ExtractionReportPanel.test.tsx src/features/materials/MaterialReader.test.tsx` → 贴结果。

## 交付说明
- 改了哪些文件、每个文件做了什么；真实测试输出原文；任何妥协明说。
