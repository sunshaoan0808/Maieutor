# 2026-12-31 目标/任务与资料生命周期彻底解耦 + 双层渐进蒸馏读取策略

## 背景与目标

1. **目标/任务与资料解耦**：
   - 此前 `Material.goals` 存在 `cascade="all, delete-orphan"`，且打开单份资料准备导图/路线时 `material_workspace_service.py` 会在后台偷偷生成单文件目标（`学习《xxx》`）。这既制造了大量单文件碎目标，也导致删资料时误删独立目标与日常任务。
   - 产品共识：目标与任务按「主题/知识点 + 时间」独立生存，资料库只是参考素材书架；删资料与保留笔记一致，只解绑引用，绝不删除任何目标或任务。
2. **双层渐进蒸馏读取（蒸馏当导航地图，原文当放大镜）**：
   - 此前 `read_distilled_knowledge` 不在 `CORE_HOT_TOOLS` 中，普通自然语言提问（如“我想学第 3 章大概有哪些知识点，帮我拆个计划”）首轮甚至看不到蒸馏读取工具，导致教练直接走 `search_materials` / `read_material` 反复切片啃原文。
   - 同时 `read_distilled_knowledge` 的 `result_cap=12000` 会把 12–15 张卡的长章节蒸馏轻微截尾（如第 10 章 14.7k 字符只保留 10/12 张卡）。

## 核心改动

### 一、目标/任务与资料生命周期解耦（后端 + 前端）

- `backend/app/models/material.py`：移除 `Material.goals` 的 `cascade="all, delete-orphan"`，与 `Material.notes` 对齐。
- `backend/app/services/material_service.py`：`_delete_material_dependents` 在删除资料前将关联 `Goal.material_id` 置空（`sync_version + 1`），保留所有目标、任务及 `Pomodoro/StudySession.task_id`，仅清理已删章节的 `chapter_id` 与 `plan_current_chapter_id`。
- `backend/app/services/material_workspace_service.py`：`auto_prepare_material_workspace` 停止自动生成单文件目标，移除 `_ensure_active_material_goal`。
- `frontend/src/features/materials/MaterialWorkspacePanel.tsx`：从 `needsPrepare` 移除 `|| !workspace.goal_id`，避免无绑定目标的已就绪资料重复触发准备接口。
- `frontend/src/features/materials/MaterialReader.tsx`、`MaterialsPage.tsx`、`MaterialBulkTools.tsx`、`useMaterials.ts`、`frontend/src/features/goals/GoalDialogs.tsx`、`frontend/src/i18n/en-US.json`：统一更新删资料/删文件夹确认弹窗文案（明确告知“你的笔记、学习目标和任务都会保留”），并在新建目标弹窗注明资料/文件夹绑定仅为可选检索范围参考。

### 二、双层渐进蒸馏读取策略（Layer 1 蒸馏地图 + Layer 2 原文放大镜）

- `backend/app/services/tool_registry.py` & `coach_tool_review_service.py`：
  - 将 `read_distilled_knowledge` 晋升至 `CORE_HOT_TOOLS` 与 `CORE_TOOL_NAMES`，自然语言首轮立即可见；
  - 将 `read_distilled_knowledge` 的 `result_cap` 从 `12000` 提升至 `24000`，确保 12–15 张完整蒸馏卡无损直达模型；
  - 补齐 `scope="document"` 参数并成对重写 `read_distilled_knowledge`（一层低耗地图）与 `read_material`（二层细节放大镜）的工具说明。
- `backend/app/services/material_distillation_service.py`、`backend/app/routers/chat.py`、`backend/app/ai/turn_runtime.py`：
  - 在 `build_distilled_knowledge_index_hint` 与主教练 `tool_guidance_text` 中明确双层读取指引：概览/盘点知识点/拆计划/跨章串联/查边界先读蒸馏；正式精讲/公式推导/代码/完整例题/图表或触发诚实边界时由教练主动按需回查原文；
  - `execute_read_distilled_knowledge_tool` 原生支持 `scope="document"`（含防剧透剥离），并在执行回执中显示友好中文标签「已蒸馏知识地图」。

## 线上真实资料实测基准（`10-第10章-多-Agent-协作.md`，49,639 字 / 12 蒸馏卡）

| 方式 | 工具调用次数 | 后端热态耗时 (ms) | 返回字符 / 估算 Token | 端到端聊天体感（含串行 LLM 往返与 Prefill） | 覆盖质量 |
|---|---:|---:|---:|---|---|
| **旧模式：搜 + 整章切片读原文** | 5–6 次（防截断需 7 次） | 358–363 ms | 105.6k–116.3k 字 / 51.1k–56.6k tok（纯原文 28.4k tok） | 约 20–55 秒（5–7 轮串行往返 + 多轮三角累积 Prefill） | 全文细节完整，但上下文极臃肿、耗时久、费 Token |
| **Layer 1：单次读蒸馏地图** | 1 次 | 33.9 ms（提速 **10.6×**） | 14.8k 字 / 8.1k tok（相对纯原文 **-71.4%**，相对 5× 读工具 **-84.1%**） | 约 4–10 秒（仅 1 轮往返） | 12/12 核心概念、前提、反例边界与总纲一步到位；刻意省略具体协议字段/实验表格数字 |
| **推荐组合：Layer 1 蒸馏 + Layer 2 定点查原文** | 2 次 | 37.8 ms（提速 **9.6×**） | 19.2k–25.5k 字 / 10.3k–13.5k tok（相对旧模式 **-76%～-82%**） | 约 7–16 秒（提速 **3×～5×**） | 既拿全章骨架，又精准补回 A2A Agent Card / 5 状态 / SSE / 实验原表数字等细节 |

## 验证情况

- 后端集成回归：`162 passed, 3 skipped`（解耦全套）+ `103 passed`（双层蒸馏全套）+ `70 passed`（合并复验）；
- 前端回归：`18 test files / 172 passed` + `tsc --noEmit` 0 报错；
- `git diff --check`：0 错误。
