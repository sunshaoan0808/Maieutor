# 蒸馏条默认收纳与停用已蒸馏结果、导图品牌化加载体验及设置内并发可调方案

> 日期：2026-12-27
> 状态：已落地并部署上线（合入 `v2.5.3` 迭代批次）
> 关联台账：[`PROMO_AND_ISSUE_LOG.md`](./PROMO_AND_ISSUE_LOG.md)（`#33`、`#34`、`#35`）

---

## 1. 背景与用户诉求

1. **已完成蒸馏的进度条太占阅读空间**：整篇资料蒸馏完成后，上方仍固定摊开约 100px 高的进度条卡片，挤占原文与 Word/PDF 预览空间；希望默认隐藏，并提供优雅轻巧的开关按钮随时展开或收起。
2. **已蒸馏完的文件也希望可停用/清除结果**：有些文档跑得太快来不及按取消，或用户事后发现不希望教练/出题参考它的蒸馏结果，需要一键「停用/不用此结果」且不再被后台自动重蒸，同时支持日后随时「重新蒸馏」。
3. **「导图与导读」加载界面过于简陋**：点击「导图与导读」等待章节提取与导图生成时，画面只显示一行裸文字 `正在提取章节...`，既不好看也不直观。
4. **并发蒸馏数在设置里向用户开放自定义**：自适应并发默认对本地 Ollama 降为 1 很贴心，但高配本地机器或局域网 vLLM 用户希望能在设置里自己调高并发数。

---

## 2. 方案设计

### 2.1 默认收纳蒸馏面板 + 操作栏胶囊切换 + 已蒸馏结果一键停用
- **操作栏轻胶囊开关（`MaterialReader.tsx`）**：
  - 在 `从资料出题` 旁新增精致的胶囊状态按钮（`✓ 已蒸馏 · N 卡` / `◎ 蒸馏中 55%` / `已停用` / `知识蒸馏`）；
  - **默认规则**：已完成（`completed`）、已跳过（`skipped_low_value`）、已取消（`cancelled`）、已停用（`disabled`）和未开始（`idle`）状态下，大卡片**默认隐藏**，零空间占用；处于 `running` / `queued` 时默认展开以便实时盯进度与点取消，但用户同样可以点胶囊一键收起；展开的面板右上角也提供一键「收起」按钮。
- **已蒸馏结果一键停用（`POST /api/materials/{id}/distillation/disable`）**：
  - 同时取消该资料（或指定章节）全部待执行/进行中任务，并将已有 `MaterialDistillation` 行状态置为 `disabled`（下游教练对话、课前备课、章节测验、笔记诊断、Anki 边界、文件夹汇总与 Skill 导出全部只读 `auto_verified`/`human_confirmed`，因此立即停止引用）；
  - 写入一条带当前 `source_hash` 的 `cancelled` 哨兵任务防止后台自动重蒸；用户后续点击「重新蒸馏」时自动覆盖恢复为 `auto_verified`。

### 2.2 「导图与导读」品牌化可视化加载卡（`MaterialWorkspacePanel.tsx`）
- 替换原先裸露的 `<p>正在提取章节…</p>` 与简陋灰条骨架，设计居中毛玻璃质感加载卡：
  - 顶部采用 Maieutor 品牌标志 `<BrandMark live spark />` 居中置于微光方圆徽章内，外圈环绕双弧柔和旋转进度光环；
  - 中部提供带流光动效的渐进式进度条与实时已用秒数提示；
  - 下部清晰展示 3 阶段大白话步骤条（`梳理文档结构` → `提炼知识脉络` → `绘制导图与导读`）以及底部轻呼吸感思维导图分支预览骨架，兼顾美观与直观；完整兼容 `prefers-reduced-motion`。

### 2.3 设置页开放「后台蒸馏并发数」自定义（零迁移持久化）
- **后端存储**：复用现有 `system_settings` 表按 `u:{user_id}:distill_conc` 存储用户偏好（`"auto"` 或 `1`～`8`），零数据库迁移，PostgreSQL 与桌面端 SQLite 通用；
- **接口**：新增 `GET /api/ai-settings/distillation` 与 `PUT /api/ai-settings/distillation`；
- **调度生效**：`get_effective_distillation_concurrency(db, user_id)` 优先采用用户手动设定的并发值（高配本地电脑或局域网大模型完全可自选 2～8 并发），未自定义时保持「云端默认 3 / 本地默认 1」自适应策略；
- **前端入口**：在「设置 → AI 模型与检索」新增精简的 **「后台知识蒸馏」** 设置组，下拉选择 `自动适配（云端 3 / 本地 1）` 或 `1 / 2 / 3 / 4 / 6 / 8 并发`，即时生效并展示当前实际生效值。

---

## 3. 涉及文件

- 后端：
  - `backend/app/services/silent_ai_policy.py`（用户自定义并发读取/保存 + 优先级生效）
  - `backend/app/routers/ai_settings.py`（新增 `GET/PUT /api/ai-settings/distillation`）
  - `backend/app/services/material_distillation_service.py`（新增 `disable_material_distillation`、`disabled` 进度状态与重蒸覆写修复）
  - `backend/app/routers/materials.py`（新增 `POST /{material_id}/distillation/disable`）
  - `backend/tests/test_distillation_cancel_and_concurrency.py`（补充停用已蒸馏结果与用户自定义并发回归测试）
- 前端：
  - `frontend/src/services/materialApi.ts` & `frontend/src/services/aiSettingsApi.ts`
  - `frontend/src/features/materials/DistillationProgressBar.tsx` & `distillationProgress.module.css`
  - `frontend/src/features/materials/MaterialReader.tsx` & `materials.module.css`
  - `frontend/src/features/materials/MaterialWorkspacePanel.tsx` & `materialWorkspace.module.css`
  - `frontend/src/features/settings/sections/AISection.tsx`
