# 2026-12-29 用户手改防覆盖、学习 DNA 正向演进与三层蒸馏全量接入主教练

- **日期**：2026-12-29
- **驱动来源**：站长深度产品审查与代码级排查（确立“用户亲手修改过的内容绝对不可被静默刷新覆盖”的硬底线，修复学习 DNA 缺少正向进步证据导致的旧盲区粘滞问题，并将三层题目蒸馏、考法图谱、争议题纠错、资料蒸馏修订与目标本体调整完整接入主教练渐进式工具集；**老用户存量资料是否升级 `EXTRACTOR_VERSION` 及静默/手动重蒸策略暂保持 `v1` 不动，留待与用户讨论后决策**）。

---

## 一、核心问题定位

1. **用户手动修改缺乏防静默覆盖护栏**：
   - **学习 DNA**：`update_learner_dna` 虽然记录了 `edited_by_user_at`，但后台自动刷新 `run_learner_dna_distillation` 未记录用户编辑过的具体字段，也未在落盘前保护这些字段，后续自动刷新可能静默覆写用户亲手调整好的学习偏好；
   - **资料蒸馏**：`MaterialDistillation` 支持 `status="human_confirmed"`，但 `run_chapter_distillation` / `run_book_distillation` / `run_document_distillation` / `run_folder_distillation` 在写库前缺少显式防覆盖门禁（且单篇文档重蒸未备份 `previous_payload_json`）。
2. **学习画像（Learner DNA）长期正向演进断连**：
   - `_collect_learner_snapshot` 目前仅喂入近 60 天错题、会话误解、记忆与行为假设，既未过滤 `mastery_status == "mastered"` 的已掌握老错题，也未接入已落地的三大正向成长证据（`p1_behavior_coach_service` 习惯退役与高自主支架、`focus_endurance_service` 专注续航成长、`OutcomeRetest` 48h 独立复测通过记录）；
   - `SYSTEM_PROMPT` 未显式要求对照正向证据将“已克服的旧盲区/已完成的思维升级”撤出，容易形成陈旧标签粘滞。
3. **主教练与三层蒸馏及目标管理存在最后几处读写盲区**：
   - 主教练无法直接查询三层题目蒸馏源与跨卷/跨练习册考法图谱（`exam_pattern_map`），也不能在对话中帮用户受控标记争议题/记录有效新解法；
   - 主教练对资料蒸馏仅只读（`read_distilled_knowledge`），不能帮用户受控修订某章知识卡（并锁为 `human_confirmed`）、一键回退或按需触发单章重蒸；
   - 主教练可调整未完成小任务（`update_task`），但不能调整学习目标本体（`Goal` 的标题、截止日期、每日时长或状态）。

---

## 二、落地架构与硬红线

### 1. 手改铁壁防覆盖
- **学习 DNA（`learner_dna_distillation_service.py`）**：
  - `update_learner_dna` 精确追踪 `user_edited_fields`（细化至 `voice_and_boundaries.tone/avoid/visual_preference` 等叶子路径）与 `user_edited_values`，并持久化 `previous_user_edited_fields` / `previous_user_edited_values` 供 `revert_learner_dna` 无损还原；
  - `run_learner_dna_distillation` 新增 `override_user_edits: bool = False`（后台静默与默认刷新严守 `False`），落盘前通过纯函数 `_merge_preserving_user_edits` 强制锁留全部用户手改字段，并将 `user_locked_fields` 注入提示输入避免 AI 输出冲突表述。
- **资料蒸馏（`material_distillation_service.py`）**：
  - 所有自动蒸馏写路径（章节/全书/单篇/文件夹）在模型调用前与落盘前均校验：若现有记录 `status == "human_confirmed"` 且 `force=False`，直接跳过返回 `reason="human_confirmed_protected"`，零 Token 消耗、零覆盖；`force=True` 显式重蒸前亦完整备份 `previous_payload_json`。
  - 保持 `EXTRACTOR_VERSION = "v1"` 不变，绝不触发存量老资料的批量自动重蒸。

### 2. 学习 DNA 正向演进闭环
- `_collect_learner_snapshot` 将近 60 天错题拆分为 `active_wrong_questions`（未掌握）与 `overcome_wrong_questions`（已掌握 `mastered`），并只读聚合：
  - `p1_behavior_coach_service.build_p1_behavior_summary`（已退役习惯 + 自主支架进展）；
  - `focus_endurance_service.load_focus_endurance_summary`（仅样本充足时注入专注续航真实变化）；
  - `OutcomeRetest` 近 60 天独立复测通过记录；
- 升级 `SYSTEM_PROMPT`：明确要求结合 `existing_dna` 与 `positive_growth_signals` 及时撤出已克服的旧盲区，同时严格尊重 `user_locked_fields`。

### 3. 主教练原生工具补全（渐进式披露，0 常驻膨胀）
- **新增只读工具**：
  - `inspect_question_distillation`（支持 `pattern_map` / `sources` / `detail` 三种只读视角，硬隔离 `reserved` 保留题防泄题，`independent_check` / `pause` 自动禁挂）；
- **新增 3 个用户确认写草案工具（严守客观历史只读红线）**：
  - `update_material_distillation`（修订知识卡并锁定 `human_confirmed` / 一键回退 / 单章显式重蒸）；
  - `report_question_dispute`（标记坏题/记录新解法，联动撤回受污染错题，不删历史测验流水）；
  - `update_goal`（调整学习目标标题、说明、截止日期、每日时长或状态，不动历史已完成任务）；
- **前端确认卡同步**：更新 `chatApi.ts` 与 `ActionDraftCards.tsx`，为 3 类新草案提供暖纸风格预览、确认与缓存联动刷新，零新增顶层入口。

---

## 三、验收标准

1. 新增/回归后端 pytest 覆盖：DNA 手改字段在静默刷新下 100% 不被覆盖、DNA 正向证据接入与已掌握错题分流、资料 `human_confirmed` 静默保护、主教练 4 个新工具（只读 + 3 写草案）权限与 `reserved` / `independent_check` 防泄题红线；
2. 前端 `tsc --noEmit`、Vitest（含 `ActionDraftCards.test.tsx` 新草案用例）与 `npm run build` 全绿；
3. `git diff --check` 0 尾随空格错误，同步更新 `docs/updates/2026/PROMO_AND_ISSUE_LOG.md`。
