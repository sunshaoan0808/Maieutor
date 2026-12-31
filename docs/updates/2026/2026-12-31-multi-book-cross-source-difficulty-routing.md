# 2026-12-31 多本同类资料「取长补短・跨书择优路由」与难度分层蒸馏

## 背景与痛点

用户在同一学科文件夹内往往会导入 3–4 本不同作者的教材、讲义与习题集（例如多本《高等数学》：有的概念直觉通俗偏基础，有的中阶计算题型全面，有的课后习题偏拔高冲刺）。旧版文件夹跨篇蒸馏预设场景仅为“一本书拆成多份分章文件”，要求 AI 合并同类项并抹去文件名差异，导致多本同类书被压平成单一雷同地图，且缺乏概念深度与习题难度的分层标注，教练难以按用户当前水平做到「集百家之所长、按难度梯度择优推荐」。

## 核心升级（零新表迁移、100% 向后兼容）

### 1. 单篇 / 单章 / 全书蒸馏新增难度分层画像（`difficulty_profile`）
- `backend/app/services/material_distillation_service.py`、`backend/app/routers/materials.py`：
  - 新增 `DifficultyProfile` 模型（`tier: foundation | intermediate | advanced | mixed`，分别代表「基础入门 / 中阶进阶 / 拔高拓展 / 阶梯综合」，附带 `concept_depth`、`exercise_difficulty`、`audience_hint` 及中英文别名归一化）；
  - 提示词明确要求如实区分正文概念深度与例题/课后习题难度（无习题时留空绝不编造）；
  - 无损合并流程（分段、全书归并、Map-Reduce）与 `format_chapter_distillation_for_prompt`、`GET /api/materials/{id}/distillation` 均透出 `difficulty_profile`。

### 2. 文件夹跨篇蒸馏升级为「多书互补与难度梯度择优路由」
- `backend/app/services/folder_distillation_service.py`：
  - **富化输入**：为文件夹内每份已蒸馏资料带入 `difficulty_profile`、多章教材的章节级 `chapter_id / chapter_title / summary_index / key_concepts`，以及同文件夹已蒸馏试卷/题集的考点与陷阱摘要；
  - **扩展向后兼容 Schema（`FolderDistillationOutput`）**：保留原有 `summary_index / mental_models / concept_chain / honest_limits`，新增：
    - `collection_mode`（`sequential_chapters` 单书分章 / `parallel_multi_source` 多书互补 / `mixed` 多源混合）；
    - `source_profiles`（每本书的难度分级、风格标签、擅长点、偏简略处）；
    - `topic_routing_map`（按知识点与难度梯度推荐最擅长的书与章节，附带 `material_id` / `chapter_id`）；
    - `perspectives_and_tensions`（不同作者讲法、证明路线或符号口径差异及融合建议）；
  - **无损归并与数据库防幻觉落地**：新增 `_synthesize_folder_lossless` 与 `_ground_folder_output`，严格校验并剔除无效/幻觉 `material_id` 与跨书错配 `chapter_id`；
  - **全链路透出**：同步更新 `get_folder_distillation_overview`、`export_folder_distillation_skill_md`、`execute_read_distilled_knowledge_tool(scope="folder"|"index")` 及 `tool_registry.py` 描述，让主教练能直接查目录/查文件夹地图并按难度梯度直跳最优书目与章节。

### 3. 前端单篇难度条与文件夹跨书择优路由抽屉
- `frontend/src/services/materialApi.ts`、`frontend/src/features/materials/DistillationProgressBar.tsx`、`distillationProgress.module.css`、`frontend/src/i18n/en-US.json`：
  - 单篇认知骨架抽屉支持展示难度分层胶囊（`基础入门` / `中阶进阶` / `拔高拓展` / `阶梯综合`）与概念/习题难度说明；
  - 文件夹认知骨架抽屉新增「多书互补合集 / 多源混合合集」标识，以及默认 6 条 + 一键展开全部的 3 块结构化视图：**各资料难度与擅长画像**、**按知识点跨书择优路由（点击可直达推荐资料/章节）**、**多书视角与口径对照**；旧缓存无新增字段时优雅隐藏零报错。

## 验证情况
- 后端集成回归：`test_two_layer_distillation_reading.py` + `test_folder_multi_book_routing.py` + `test_silent_distillation_pipeline.py` + `test_distillation_mindmap_v2.py` + `test_p1_exam_pattern_map.py` 全部通过；
- 前端回归：`17 test files / 168 passed`、`tsc --noEmit` 0 报错、`npm run css:audit` 0 未定义变量、`i18n` 审计 0 遗漏；
- `git diff --check`：0 尾随空格错误。
