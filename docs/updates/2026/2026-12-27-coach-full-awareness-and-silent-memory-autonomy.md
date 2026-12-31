# 主教练全域感知与受控编辑、客观事实只读红线及记忆/DNA 三色静默自治方案

- **日期**：2026-12-27
- **版本目标**：`v2.5.3`（与前期桌面端融合顶栏、网址离线图文、重试版本切换及首批 5 大主教练工具合并发布）
- **驱动来源**：站长产品架构决策与真实使用痛点复盘

---

## 一、背景与真实问题

通过对 Maieutor 全系统 60+ 后端路由与 45 个现有主教练工具的完整盘点，发现两类核心体验缺口：

### 1. 主教练仍有系统盲区，且缺少“可塑内容编辑 vs 客观事实只读”的显式权限宪法
- **读取盲区**：
  1. 长期记忆只能按关键词检索一小部分已确认条目（`search_memories`），无法全面体检整个记忆库（总览分布、锁定项、静默观察池、待合并建议、冲突项、教练实际看到的指令视图）。
  2. 学习 DNA（`read_distilled_knowledge(scope="learner_dna")`）仅返回静态 JSON，看不到版本演进、证据就绪度与来源支撑，主教练也无法在用户要求时协助微调或重算。
  3. 学习统计（`get_study_stats`）只有汇总数字，无法只读查阅**番茄钟逐条专注流水、放弃率与高效时段分布、章节测验与答题得分历史、每日交接复盘**，难以做深度归因。
  4. 资料库与笔记都必须靠猜关键词搜索，主教练看不到**完整文件夹目录树与各篇蒸馏进度**，甚至**无法读取单篇笔记的完整正文**（只有搜索截断片段）。
  5. 复习卡（Anki）只能查“今天到期的队列”，无法按牌组/资料全量浏览并定位反复记不住的**顽固卡/易忘卡（Leech）**。
- **编辑盲区**：主教练能新建笔记/卡片/错题/任务，却无法帮用户**修改/删除/锁定/合并长期记忆、修订学习 DNA、润色已有笔记、整理资料归属目录、精修闪卡正反面与错题复盘、调整未完成任务**。
- **防造假红线需显式固化**：真实发生过的客观学习历史（如已完成的 40 分钟番茄钟不能被改成 60 分钟、测验得分、FSRS 复习日志、每日学习统计与历史对话原文）必须代码层永久只读，绝不允许篡改。
- **上下文开销顾虑**：所有新增能力必须遵循**渐进式按需披露（Progressive Disclosure）**——平时隐藏在 `load_tools` / `load_skill` 目录中，0 日常上下文膨胀，仅在用户提及对应主题时按触发词或按需加载，并自动参与 `coach_tool_review_service` 的个人高频热池排序。

### 2. 长期记忆自动更新仍有“决策噪音”，且依赖生硬的每日条数硬上限
- 尽管系统已具备对话空闲摘要、睡前整合、部分高相似（≥90%）自动合并与 DNA 自动提纯，但仍存在 3 处遗留漏口：
  1. `coach_sleep_memory.py` 规则过严：大量对话里重复显现的学习习惯/偏好因未在测验里逐字出现，被一刀切打成 `staged` 丢进「需决策」。
  2. `memory_compaction_service.py` 中 48 小时无提示独立复测通过后的 `evolve`（薄弱点演进为已巩固）以及 0.82–0.89 高度相似无冲突条目仍在等待人工点按钮。
  3. `distillation_policy_service.py` 与 `memory_decision_policy.py` 使用 `daily_decision_cap`（默认每日 3 条）硬性拦截截断：既可能把真正重要的自相矛盾挤掉或静默丢弃（`daily_decision_cap_reached`），又没有从源头消除低价值猜测噪音。

---

## 二、核心设计方案

### 模块 A：主教练三层权限宪法与按需加载工具体系

| 权限层级 | 定位 | 具体范围 | 落实机制 |
| :--- | :--- | :--- | :--- |
| **Tier 1：全域只读** | 读遍整个系统，绝无盲区 | 资料目录树与蒸馏状态、笔记全文、记忆库全景、DNA 深度诊断、番茄钟/测验/交接/日统计明细、闪卡全量与易忘卡、星图/路线/错题/对话 | 全部注册为按需加载的只读 Tool（`kind="read"`），平时隐藏在 `load_tools` 极简目录，命中 `_CONTEXTUAL_TOOL_HINTS` 时首轮直出 |
| **Tier 2：受控编辑** | 帮用户维护知识、记忆与计划 | 记忆增删改锁/合并消歧、DNA 修订或触发重算、已有笔记修改润色、资料目录归类/重命名、闪卡正反面与错题复盘精修、未完成任务属性调整 | 全部注册为确认草案 Tool（`kind="write_draft"`），生成清晰对比确认卡片，用户一键确认才落库并同步刷新前端缓存 |
| **Tier 3：事实红线** | 真实学习历史绝不可篡改 | **历史番茄钟时长/状态、测验与练习得分、FSRS 复习打卡日志、每日学习统计 `DailyStat`、历史对话原文** | **代码层不提供任何写/删接口** + 写死在主教练系统指令中；若用户要求篡改（如把 40 分钟改 60 分钟），主教练礼貌拒绝并引导做客观复盘 |

#### 新增 6 个按需只读 Tool + 1 个按需 Skill
1. `inspect_memory_system`：全景输出长期记忆各分类/状态统计、已激活记忆、已锁定记忆、黄灯静默观察池摘要、待合并提案、真正红灯冲突列表与教练生效指令预览。
2. `inspect_learner_dna`：输出完整学习 DNA、版本号、更新时间、证据就绪度（已累计实质对话/资料/记忆数及门槛进度）、跨章迁移规则与高发踩坑点。
3. `inspect_study_records`（严格只读）：按时间范围（默认近 14/30 天）返回**番茄钟逐条流水 + 完成/中断统计 + 高效时段分布**、**章节测验与练习得分明细**、**每日学习交接单（LearningHandoff）**与**每日学习趋势（DailyStat）**，明确标注 `read_only_fact=True`。
4. `browse_workspace_catalog`：无需猜关键词即可通览整个资料库文件夹树、文档列表、各篇蒸馏状态（`auto_verified` / `pending` / `needs_review` / 未蒸馏）以及全部笔记目录清单。
5. `read_note`：按 `note_id`（或精确标题匹配）读取单篇笔记完整正文、标签、关联笔记与更新时间。
6. `browse_review_cards`：按牌组/关键词/状态全量浏览 Anki/复习卡，自动标注高失误/低熟练度的**顽固易忘卡（leech）**，严格不暴露 FSRS 修改能力。
7. 内置按需 Skill `self_audit`（注册于 `LOADABLE_SKILL_SUMMARIES` 与 `chat_skill_registry.py`）：平时隐藏在 `load_skill` 里零上下文占用，当用户要求“全面体检学习状态 / 深度分析 DNA 与习惯”时加载交叉诊断方法论。

#### 新增 7 个受控编辑确认卡 Tool（`COACH_DRAFT_TOOLS`）
1. `manage_memories`：支持 `update` / `delete` / `lock` / `unlock` / `approve_compaction` / `dismiss_compaction` / `resolve_conflict` 批处理草案；确认后走原装记忆治理/锁定/合并接口，支持无损审计追溯。
2. `update_learner_dna`：支持修订 DNA 局部字段（`patch`）或触发后台重新提纯（`refresh`），保留版本快照可回退。
3. `update_note`：修订已有笔记的标题、正文或标签（支持全文替换或追加润色段落）。
4. `organize_materials`：批量将资料移动至目标文件夹或规范命名（同步更新 `Material.title` 目录前缀与 `folder_source="manual"`），绝不删内容。
5. `update_review_card`：仅修改闪卡正面问题、背面答案、提示或牌组名称；**代码层严禁修改 FSRS `due`/`interval`/`ease`/`lapses`/`reps` 或复习记录**。
6. `update_wrong_question`：仅补充/修订错题的错因分析、复盘笔记、解题思路或掌握备注；**绝不篡改历史答题对错记录**。
7. `update_task`：仅调整**未完成任务**的标题、截止日期、优先级、预计耗时或归属目标；若目标任务已完成，拒绝篡改其完成状态与历史打卡时间。

---

### 模块 B：长期记忆与学习 DNA「三色静默自治」升级（取消死板每日硬上限）

彻底替换“每天最多放 3 条进需决策、超了就硬截断丢弃”的粗暴做法，改为源头分级治理：

1. **三色分级自治引擎（`memory_decision_policy.py`）**：
   - **绿灯（`green` — 静默自动生效 + 保留无损撤销）**：
     - 无冲突且满足重复印证（`sightings >= 2`，含黄灯观察池再次命中自动转正）的习惯/偏好/弱项；
     - 高可信度显式陈述与客观学习事件（如 48 小时独立复测通过后的 `evolve` 演进）；
     - 精简合并升级：在**零极性反转、零数学/代码符号差异、不覆盖锁定记忆**前提下，规则自动合并阈值从 `0.90` 温和放宽至 `0.82`，LLM 语义等价/包含合并继续静默执行并保留完整 `snapshot_before` 撤销快照。
   - **黄灯（`yellow` — 静默观察池，零打扰用户）**：
     - 单次出现的弱推测、软偏好、低把握初步观察，不再塞进「需决策」列表打扰用户！
     - 写入 `status="tentative"`、`review_status="tentative"`，设置 `expires_at = now + 14 天`（记录观察次数 `sighting_count`）；
     - **自动转正**：后续对话/睡前整合再次捕捉到语义一致的信号（`sighting_count >= 2`）→ 静默升级为 `status="active", review_status="confirmed", confirmed_by="auto"`；
     - **自动消亡**：14 天内未被再次印证（或被相反行为覆盖）→ 后台周期巡检静默归档过期，全程零弹窗。
   - **红灯（`red` — 真正自相矛盾才请用户拍板，不再用每日条数硬截断）**：
     - 仅当新信号与已有已确认记忆存在**明确极性/方向冲突**，或试图**改写用户手动锁定的记忆**时，才进入 `review_status="staged"`；
     - 取消 `daily_decision_cap_reached` 静默丢弃逻辑（保留配置字段向后兼容但不再强行吞掉真实冲突）；
     - **对话内顺口确认**：`memory_context_service.py` 在话题高度相关时，可附带最多 1 条极简红灯冲突提示，允许主教练在对话中自然问一句后直接通过 `manage_memories` 确认卡顺手化解，无需切去设置页审批。
2. **学习 DNA 纯自动派生零决策**：
   - 当后台自动生效/合并了新记忆或完成重要学习复盘后，自动通过 `maybe_queue_learner_dna_distillation` 静默排队迭代 DNA 版本，绝不向用户弹审批项；用户仅在主动想纠偏时通过 DNA 页或主教练 `update_learner_dna` 微调/一键回退。

---

## 三、模块分工与并行开发计划

1. **子智能体 1（后端 · 主教练全域工具与红线）**：
   - 新增 `backend/app/services/coach_omniscient_tools.py`、`backend/tests/test_coach_omniscient_tools.py`
   - 更新 `tool_registry.py`、`chat_skill_registry.py`、`coach_tools.py`、`chat_tool_dispatch.py`、`agent_service.py`、`turn_runtime.py`、`test_coach_action_drafts_s6.py`
2. **子智能体 2（后端 · 三色静默记忆自治与 DNA 联动）**：
   - 更新 `memory_decision_policy.py`、`coach_sleep_memory.py`、`conversation_digest_service.py`、`agent_memory_learning_service.py`、`memory_service.py`、`memory_compaction_service.py`、`coach_idle_digest_worker.py`、`memory_context_service.py`
   - 新增 `backend/tests/test_silent_memory_autonomy.py` 并更新既有治理测试
3. **子智能体 3（前端 · 7 类受控编辑确认卡与记忆页静默自治展示）**：
   - 更新 `frontend/src/services/chatApi.ts`、`frontend/src/features/coach/ActionDraftCards.tsx`、`actionDraftCards.module.css`、`ActionDraftCards.test.tsx`，以及记忆页静默自治文案适配

---

## 四、验收标准
1. 主教练平时初始工具槽位仍严格控制在 ≤ 10 个，新增工具平时零上下文膨胀，命中中文自然口语时首轮直出；`self_audit` Skill 按需加载。
2. 全域只读测试覆盖记忆体检、DNA 诊断、番茄钟/测验/交接只读流水、目录树与笔记全文、闪卡与易忘卡；代码层不存在任何修改历史番茄钟/测验得分/FSRS 日志的写工具。
3. 7 类受控编辑工具均生成对应前端确认卡，用户确认后准确写库、不碰客观事实字段并联动刷新前端缓存。
4. 三色记忆自治测试覆盖：单次弱推测进黄灯观察池不进「需决策」、二次印证静默转正绿灯、14 天未复现静默过期、48h 复测自动演进、真冲突不受每日 3 条硬上限拦截且可在对话中消解。
5. 全量后端 pytest、前端 `tsc --noEmit` + Vitest 100% 通过，`git diff --check` 无告警，线上构建部署并实机验证通过。
