# Word/PDF 预览居中满宽与全屏阅读、蒸馏一键取消及自适应并发蒸馏方案

> 日期：2026-12-27
> 状态：已落地并部署上线（合入 `v2.5.3` 迭代批次）
> 关联台账：[`PROMO_AND_ISSUE_LOG.md`](./PROMO_AND_ISSUE_LOG.md)（`#30`、`#31`、`#32`）

---

## 1. 痛点与根因定位

1. **Word / PDF 原版预览“偏歪且右侧被裁切”**：
   - `PdfCanvasViewer.tsx` 初始化默认缩放写成了 `scale = 1.1`（110%），又叠加在 `fitScale = (stageWidth - 28) / baseViewport.width` 上，导致每一份 Word 预览与 PDF 原件一打开就比容器本身宽出 10%，右侧内容（例如简历头像、时间栏、报表标签）直接溢出被截断，看起来歪向一侧；
   - 同时阅读正文区 `--reader-measure` 默认锁定在 `44rem`（704px），展示 A4 排版简历、表格或多栏研报时偏窄，也缺少全屏沉浸阅读切换。
2. **后台蒸馏无法主动取消**：
   - 进度条仅展示 `排队中 20%` / `蒸馏中 55%`，前后端均未提供取消接口与按钮；用户不想蒸某份文档时只能干等或眼看它烧额度。
3. **多文档/多章节蒸馏全串行、速度偏慢**：
   - `run_due_chapter_distillations` 采用逐条 `for` 循环串行 `await`，且 `CoachIdleDigestWorker` 每轮仅拉取 `limit=2` 条后需等待下一个 60 秒轮询周期，遇到整本书或批量导入 10+ 文档时耗时过长。

---

## 2. 解决方案

### 2.1 Word / PDF 预览居中满宽 + 全屏模式
- **修复默认 110% 溢出**：`PdfCanvasViewer.tsx` 默认 `scale` 改为 `1.0`（精准 100% 适合容器宽度，`fitScale = (stageWidth - 32) / baseViewport.width`），纸张水平严格居中、左右对称留白，彻底消除 Word 与 PDF 右侧裁切；
- **原版模式智能扩宽**：`MaterialReader.tsx` 在原版 PDF/Word 预览模式下为 `.readerBody` 标记 `data-wide-original="true"`，将容器宽幅从 `44rem` 平滑扩展至 `min(58rem, 100%)`（约 928px），A4 页面与复杂表格清晰舒展；
- **新增「全屏阅读」切换**：工具栏新增全屏按钮（支持 `Esc` 退出），打开 macOS 风格毛玻璃全屏画布，配合 `ResizeObserver` 自动高清重绘；
- **升级多页连续滑动浏览**：重构 `PdfCanvasViewer` 为多页纵向连续流（嵌入模式自适应 `max-height: min(82vh, 980px)` 展示框内平滑滚轮/触控板滑动，工具栏常驻顶部不滚走），通过 `IntersectionObserver` + 视口窗口虚拟化按需渲染当前页与邻近页，滚动时顶部页码与阅读尺实时联动、点击上下页或目录则平滑滚动定位，数百页大 PDF 亦流畅省内存。

### 2.2 一键取消蒸馏（单篇 / 单章 / 整书 / 文件夹全覆盖 + 竞态安全）
- **后端接口**：
  - `POST /api/materials/{material_id}/distillation/cancel`（可选 `chapter_id`）：将关联的 `pending` / `running` 蒸馏任务（`distill_document` / `distill_chapter` / `distill_book` / `distill_exam`）标记为 `cancelled`，清除租约；
  - `POST /api/materials/folders/distillation/cancel`：取消文件夹合成任务及下属待执行成员任务；
- **执行中竞态防护**：若取消时某个 `running` 任务正在等待 LLM 返回，回写阶段会二次核查 `AgentJob.status == "cancelled"`，一旦已取消则直接丢弃结果并清理本次落盘行、绝不回写成 `completed`；且 `cancelled` 状态不会被后台自动重试（除非用户主动再点「重新蒸馏」）；
- **前端交互**：`BookDistillationBar`、`ChapterDistillationBar` 与 `FolderDistillationBar` 在 `排队中` / `蒸馏中` 状态下清晰显示 **「取消」** 按钮，取消后状态立即切换为 `已取消`，并保留一键「重新蒸馏」。

### 2.3 自适应并发蒸馏引擎（云端快跑 + 本地防爆显存 + 连续排空）
- **配置项（`backend/app/config.py`）**：
  - `SILENT_DISTILLATION_MAX_CONCURRENCY = 3`（云端 API 单用户默认 3 并发同时蒸馏不同章节/文档，可配 1～8）；
  - `SILENT_LOCAL_DISTILLATION_MAX_CONCURRENCY = 1`（本地 Ollama / loopback 自动降级为 1 串行，避免单机统一内存/显存 OOM 或集体超时）；
- **并发调度（`run_due_chapter_distillations`）**：
  - 抢占一批到期任务（单轮上限提升至 `max(6, max_concurrency * 2)`），先按用户判定是否本地模型提供方，再通过 `asyncio.Semaphore` + `asyncio.gather` 对云端任务并行执行，单用户遇退避/429 时自动熔断后续派发；
  - SQLite 桌面模式下自动收紧云端并发上限至 `min(2, cloud_conc)`（本地 Ollama 仍为 1），并保持零长锁写库；
- **消除 60 秒空等**：`CoachIdleDigestWorker` 每轮执行完蒸馏后若检测到仍有到期 `pending` 任务且本轮顺利推进，自动触发短延迟续跑，批量文档/全书蒸馏提速 **3～5 倍**。

---

## 3. 涉及文件

- 前端：
  - `frontend/src/features/materials/PdfCanvasViewer.tsx` & `pdfViewer.module.css`
  - `frontend/src/features/materials/MaterialReader.tsx` & `materials.module.css`
  - `frontend/src/services/materialApi.ts`
  - `frontend/src/features/materials/DistillationProgressBar.tsx` & `distillationProgress.module.css`
- 后端：
  - `backend/app/config.py`
  - `backend/app/services/silent_ai_policy.py`
  - `backend/app/services/material_distillation_service.py`
  - `backend/app/services/folder_distillation_service.py`
  - `backend/app/services/coach_idle_digest_worker.py`
  - `backend/app/routers/materials.py`
  - `backend/app/routers/folder_mindmaps.py`
  - `backend/tests/test_distillation_cancel_and_concurrency.py`（新建）
