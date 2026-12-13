# 阅读体验刷新计划（2026-12-13 刷新）

> **For Hermes:** 用 `subagent-driven-development` 逐任务派单；本文件是唯一排期事实源，与 `docs/roadmap.md` §0.4 同步。
> 上一版基线：`docs/plans/2026-12-11-competitor-baseline.md`（下称"基线"）、`docs/plans/2026-12-10-scanned-epub-ocr-pipeline.md`（下称"OCR 管线"）。

**Goal:** 在不动 MIT 许可、不重写现有阅读链路的前提下，把 leeef-reader 的阅读能力（经 MIT 的 foliate-js）与配图清洗收尾合并成一条可派单、可验收的排期。

**Architecture:** 两条线。A 线收尾已上线的配图清洗（后端脚本，无 UI 风险）；B 线新增 EPUB 阅读（前端懒加载 foliate-js web component + 后端原文件直读），其后按 P1–P4 依次补裁边、金句卡、阅读统计、MCP 教材域工具。

**Tech Stack:** FastAPI + SQLAlchemy async + Alembic / React 18 + Vite 8 + Radix + CSS Modules / foliate-js（MIT，上游 pin）+ fflate + pdfjs-dist 4.10.38。

---

## 0. 本次刷新的四条裁决（先解决冲突，再排期）

### 裁决 1：`EPUB CFI` 有条件解冻

基线 §3「明确不做」冻结了 `相邻高亮自动合并、向量时钟多端合并、EPUB CFI`，理由是"收益低于维护成本"。该结论成立的**前提是当时不做电子书阅读**——CFI 唯一用途就是 EPUB 内部定位。

现在要上 EPUB 阅读，定位没有第二个标准方案。**解冻范围严格限定**：
- 允许：EPUB 单书内部的阅读位置与高亮锚点（`reading_state` 增列 `epub_cfi`）。
- 不允许：拿 CFI 做多端进度合并、做相邻高亮自动合并（这两项继续冻结）。
- 冻结条款原文保留，加注"EPUB 阅读落地时按此范围解冻，超出范围需重新评估"。

### 裁决 2：EPUB 阅读对「新增业务页面」冻结条款的对答

`roadmap.md` §8 要求新增页面必须回答"降低了哪个行为的执行阻力"。回答：

现在 `.epub` 上传后只走 `backend/app/utils/file_extract.py:_extract_epub` 抽纯文本，**排版、图、表、公式图全部丢失**。用户读图文混排教材时，App 内读完文字还得回桌面打开原文件对图——阅读行为在 App 内实际无法完成，执行阻力是"跳出 App"。EPUB 阅读消掉的就是这一步。这不是加一个花哨页面，是补完"教材能在 App 里读完"。

### 裁决 3：顺序按维护约定走，A 线先收口

`roadmap.md` §9：「一条线收口再开下一条；跨阶段并行仅限『立即轨道 + Phase 0』」。

所以：**A 线（配图清洗收尾）先收口**，A1 可立刻跑（10 分钟），A2/A3 是脚本健壮性，A5 单独立项。B 线在 A1 完成后开，B1/B2 与 A2/A3 可并行（不同文件、不同技术栈）。

### 裁决 4：leeef 代码一律不搬，只吃 MIT 依赖

已实测（详见 `docs/leeef-reader-absorb.md`）：leeef 是 AGPL-3.0，Maieutor 是 MIT；它能提供的能力实际都在其 vendored 的 **foliate-js（MIT）** 里。所以我们引入**上游 foliate-js**，不碰 leeef 的 5.5 万行 React 层，也不 copy 它改过路径的 vendored 目录（`view.js` 里 `import('./vendor/zip.js')`、`pdf.js` 里 `new URL('vendor/pdfjs/…')` 会直接打断 Vite 打包，已实测报 `[UNRESOLVED_IMPORT]`）。

---

## 0.5 进度快照（2026-12-13 收口，助手实测，非 agent 自述）

- A1 彩色档：**完成** —— `--include-color` 重跑，`applied=146`，`diff=161/161`
- A2 `--restore` 权限：**完成** —— 显式 `chmod 0o644` + 重试；测试覆盖
- A3 单实例锁：**完成** —— 锁文件移出数据目录，实测第二实例 `rc=2`，数据目录零残留
- A4 QA 脚本归位：**完成** —— `backend/scripts/qa/{mint_readonly_token,time_single_figure}.py`
- A5 `p32_img2` 灰底：**不采纳，已回退** —— 分块除法实测 4 样本 0 胜 2 负 2 平，门槛方向反了（详见 `issues.md`）
- B0 spec：**完成** —— `docs/superpowers/specs/2026-12-13-epub-reader.md`
- B1 foliate-js：**完成** —— `frontend/scripts/sync-foliate.mjs`，pin `78914aef`，`--check` 通过
- B2 `EpubReader`：**完成** —— `kind === 'epub'` 分支已接；`vitest` 13 passed
- B3 进度 / CFI：**完成** —— `_mode` 白名单加 `epub`，`offset`=spine 序号；`EpubReader` 走 `readerStateApi`，localStorage 降为兜底。真机闭环：翻两节 → `5/14` + 后端 `mode=epub, offset=4`，清 localStorage 重开仍 `5/14`
- B2 补记：真机验收发现并修掉两个「进度被清零」缺陷（`MaterialReader` 文本滚动 flush 覆盖 EPUB 进度、`EpubReader` 挂载即写）；`EpubReader.test.tsx` 17 passed，前端全量 **1265 passed**，`vite build` rc=0
- B4 后端 EPUB 直读：**已具备** —— `GET /api/materials/{id}/file` + Starlette `FileResponse` 原生 Range；本轮补 9 例契约测试
- B5 真书验收：**完成** —— `11` / `1342` / `84` 三本 Gutenberg + `synthetic_scan` 扫描书

## 1. 现状基线（仓库实测，HEAD `c329ff3`）

| 能力 | 状态 | 证据 |
|---|---|---|
| PDF「原版 / 重排文本」双模式 | 已有 | `MaterialReader.tsx:1893`（`pdfViewMode === 'pdf'` → `PdfCanvasViewer`）、`pdfBlocks.ts`（块级重排 + 页码/图注识别） |
| 划词问教练 | 已有 | `LessonPage.tsx:252`（`getSelection` + 划词气泡） |
| 朗读 | 已有 | `features/materials/useSpeech.ts`，`MaterialReader`/`PdfCanvasViewer` 均已接 |
| 批注 / 阅读锚点 | 已有 | `ReaderMarksPanel.tsx`、`readingAnchor.ts`、`models/reading_state.py` |
| 对外 MCP | 已有（learning 域） | `backend/app/mcp/server.py`（553 行 + OAuth + 审计），工具全是 learning/handoff/anki 类 |
| EPUB 阅读 | **缺** | `.epub` 仅在 `ALLOWED_EXTENSIONS` 与 `_extract_epub`（抽文本）出现 |
| 自动裁白边 | **缺** | `scan_page_enhance.py` / `figure_enhance.py` 内无 crop 逻辑；前端无 crop |
| 书摘金句卡 | **缺** | `ReaderMarksPanel` 无导出；仅 `PdfCanvasViewer:391` 有页面 `toBlob` |
| 阅读时长 / 连续天数 | **缺** | `models/` 无 sessions 表；`user_profile.py:80` 仅学习模式 `max_streak` |
| MCP 教材域工具 | **缺** | `server.py` 无 `list_materials` / `create_excerpt` 类工具 |

**风险项（必须先处理）**：`git status` 显示下列文件是未追踪状态（`??`），磁盘上存在、git 里没有，一次误操作就没了：
```
backend/app/services/figure_enhance.py
backend/scripts/enhance_figure_assets.py
backend/tests/test_figure_enhance.py
```
A1 之前先 `git add`（只入索引、不 commit）保护，commit 待批。

---

## 2. A 线：配图清洗收尾（先收口）

来源：`issues.md` §「待办（2026-12-13 配图清洗收尾）」。A1 立刻做，A2–A5 可并行。

### A1 恢复彩色档 146 张
- **命令**：`docker exec -w /app maieutor-backend-1 python -m scripts.enhance_figure_assets --material 9 --include-color`
- **期望**：处理 146 张；备份 161 张中"与现图相同"的数量从 146 降到 0。
- **复核**：`/root/.venvs/srlab/bin/python -c` 逐字节比对脚本（已在 `/root/srlab/verify_pool.py`），并要求暗部像素比例与色相前后一致（leeef 无关，这边是自家门控）。
- **注意**：跑之前先确认无第二个进程在跑同脚本（`ps aux | grep enhance_figure`），本轮已经因此踩过坑。

### A2 修 `--restore` 的 PermissionError
- **文件**：`backend/scripts/enhance_figure_assets.py`
- **改法**：restore 分支 `shutil.copy2` 后补 `os.chmod(dst, 0o644)`，失败重试一次；并用 `docker exec -u 10001` 作为文档推荐用法。
- **验收**：容器内 `--restore --material 9 --dry-run` 与实际恢复各跑一次，均 exit 0；恢复后图片 `PIL.verify()` 通过。

### A3 加单实例锁
- **文件**：`backend/scripts/enhance_figure_assets.py`
- **改法**：入口 `fcntl.flock(LOCK_EX | LOCK_NB)`，占用时打印"已有实例在跑"并 exit 2；manifest 只写本次实际落盘的 key。
- **验收**：同时起两个实例，第二个 exit 2；manifest 条数等于本次实际改动数。

### A4 临时 QA 脚本归位
- **文件**：`backend/scripts/_qa_token.py`、`backend/scripts/_timing_enhance.py`
- **改法**：移到 `backend/scripts/qa/`，各加 3 行 docstring 说明用途与"仅本地只读验证"，`_qa_token.py` 默认 TTL 改 5 分钟并打印有效期。
- **验收**：`python -m scripts.qa._qa_token` 可签出 token；仓库根 `grep -rn "_qa_token"` 无残留旧路径引用。

### A5 `p32_img2` 整页灰底
- **文件**：`backend/app/services/scan_page_enhance.py`
- **改法**：新增分块 85 分位背景除法（先 32×32 分块求分位，再双线性放大成背景图做除法），仅在 `halo > 0.5` 且 `spread` 低于阈值时启用。
- **验收**：`p32_img2` 脏像素 26.66% → ≤10%，OCR 字符数跌幅 ≤1%，单张耗时 <2s。

---

## 3. B 线：EPUB 阅读（P0）

### B0 决策文档（必须先写）
- **文件**：`docs/superpowers/specs/2026-12-13-epub-reader-scope.md`（按 `roadmap.md` §9 要求，决策变更必须留文档）
- **内容**：范围（EPUB2/3 流式 + 图文混排）、非目标（不做 MOBI/AZW3/FB2，不做离线全量）、CFI 解冻范围、许可结论（不搬 AGPL 代码）、回滚开关（前端路由级 feature flag）。

### B1 引入 foliate-js（MIT）
- **文件**：`frontend/package.json`（加 `fflate`）、`frontend/scripts/sync-foliate.mjs`（新建）、`frontend/public/vendor/foliate/`（构建产物目录）
- **做法**：以 git 依赖或 vendored 上游方式引入 `johnfactotum/foliate-js`；`sync-foliate.mjs` 从 `node_modules/pdfjs-dist` 复制 `pdf.mjs` / `pdf.worker.mjs` / `text_layer_builder.css` / `annotation_layer_builder.css` 到 `public/vendor/foliate/pdfjs/`（照抄 OCR 管线同类做法，别依赖手工拷贝）。
- **验收**：`cd frontend && node scripts/sync-foliate.mjs && npx tsc --noEmit` 通过；`vite build` 产物中 foliate 在独立 chunk（`grep -l foliate dist/assets/*.js`），主 bundle 体积增幅 <20KB。

### B2 `EpubReader` 组件
- **文件**：`frontend/src/features/materials/EpubReader.tsx`（新建）、`MaterialReader.tsx`（在 `kind === 'pdf'` 分支旁加 `kind === 'epub'` 分支）、`frontend/src/features/materials/epub.module.css`（新建）
- **做法**：`React.lazy` 加载；`<foliate-view>` 挂载后 `open(book)`；目录侧栏、上一页/下一页、进度条；字号/行距跟随现有阅读设置；TTS 复用 `useSpeech`（先不做句级高亮同步）。
- **测试**：`frontend/src/features/materials/EpubReader.test.tsx`（新建）——mock `foliate-view`，断言：打开后调 `goTo` 首章、目录项点击触发 `goTo`、卸载时释放 view。
- **验收**：`cd frontend && npx vitest run src/features/materials/EpubReader.test.tsx` 全绿；`npx tsc --noEmit` 无新错。

### B3 进度与 CFI 锚点
- **文件**：`backend/app/models/reading_state.py`（加 `epub_cfi` 列）、`backend/alembic/versions/<new>.py`（新迁移）、`backend/app/services/reading_state_service.py`、`frontend/src/features/materials/readingAnchor.ts`
- **做法**：CFI 与现有指纹锚点并存，读取时优先 CFI；历史数据无 CFI 时回退现有重定位逻辑（不破坏已上线的自愈能力）。
- **验收**：`/root/.venvs/maieutor-m1/bin/python -m pytest backend/tests/test_reading_state.py -q` 全绿；手测：关闭重开同一本 EPUB 回到原位置；在另一设备打开同一本（同账号）位置一致。

### B4 后端 EPUB 直读
- **文件**：`backend/app/routers/materials.py`（新增 `GET /api/materials/{id}/file` 的 epub 分支或复用现有 file 路由）、`frontend/src/features/materials/useMaterials.ts`（`materialFileUrl` 支持 epub）
- **做法**：确认 EPUB 原文件已落盘（上传时保留原始文件，不只有抽取文本）；`Content-Type: application/epub+zip`；鉴权沿用现有材料权限。
- **验收**：`curl -H "Authorization: Bearer <临时只读 token>" /api/materials/{id}/file -o /tmp/x.epub` 后 `unzip -l /tmp/x.epub` 有 `META-INF/container.xml`；未授权用户 403/404。

### B5 P0 验收（真实书）
- 3 本真书：纯文 EPUB、图文混排、含脚注/目录多级。
- 指标：打开成功率 100%；翻页无可感白屏；进度复现位置误差为 0（CFI 精确）；安卓真机（390 宽）文字不溢出。
- 失败即回滚：feature flag 关闭，材料页回退到「纯文本」渲染（现状行为）。

---

## 4. 后续阶段（A/B 收口后再排，不提前开工）

| 阶段 | 内容 | 关键决策点 |
|---|---|---|
| P1 裁边 | 后端 `scan_page_enhance` 加分块泛白扫描 + 裁切，记原始 bbox | 与 A5 同一函数，A5 完成后再动，避免撞车 |
| P2 金句卡 | `ReaderMarksPanel` → 3 主题卡片 → `toBlob` 导出 / Web Share | 底层可用 foliate `quote-image.js`（MIT），UI 自研 |
| P3 阅读统计 | 心跳 → `reading_sessions` 表 → 今日时长/连续天数/时段 | 与现有学习统计分表，不混 `user_profile` |
| P4 MCP 教材域 | `list_materials` / `search_materials` / `get_material_excerpts` / `create_excerpt` / `get_reading_state` | 复用现有 OAuth scope 与审计中间件 |

---

## 5. 派单切片（可并行组）

| 组 | 任务 | 文件冲突 | 建议 |
|---|---|---|---|
| G1 | A1 → A2 → A3 | 同 `enhance_figure_assets.py`，必须串行 | 一个派单，内部顺序执行 |
| G2 | A4 | 独立新目录 | 可与 G1 并行 |
| G3 | B0 → B1 → B2 | `MaterialReader.tsx` 独占 | 一个派单，串行 |
| G4 | B4 + A5 | 后端不同文件 | 可与 G3 并行 |
| G5 | B3 | 依赖 B2 的 CFI 产出 | G3 之后 |

派单铁律（沿用 M2 执行细则）：禁 `git reset/checkout/stash/commit/push`；禁动他人未提交文件；agent 自述不算验收，主 agent 必须自己跑测试与构建。

---

## 6. 冻结清单更新

沿用 `roadmap.md` §8 与基线 §3，本次只加两条注：

- `EPUB CFI`：按裁决 1 有条件解冻（单书定位/高亮锚点），多端合并与高亮自动合并继续冻结。
- `foliate-js`：以 **MIT 上游**方式引入；禁止 copy leeef 的 vendored 目录或其 React 层（AGPL）。若未来要改这条，必须先把 Maieutor 整体许可问题解决。

**不做**：MOBI/AZW3/FB2 首版不支持；不做 S3/WebDAV 端到端同步；不做 Tauri 式原生截屏翻页；不接 EdgeEver。
