# B1–3｜章节自测、独立输出与复测取证

**结论：章节自测和任务输出是两条链。** 普通章节自测即使满分也不会自动产生任务评估；错题走错题本和复习计划，不等于安排了目标复测。任务练习在有可核验题源、概念对应、独立作答的条件下可走通首答、补学、到期变式、能力证据。到期缺变式优先引导补题；截至 2027-01-01 已在临时 SQLite 栈用桌面 headless Chromium 走通一次完整界面链路（见下方复审更新），仍未验安卓真机与生产环境。

## 复审更新（下方现场记录为修复前基线）

- **真实浏览器复验（2027-01-01，临时 SQLite 栈 · 桌面 headless Chromium 1280×900，非生产非安卓）**：`/today` 主卡「选择复测题目」→ 点进 `/practice/1?evaluation=1` 见「复测缺题」→ 页面内注入 CSV 点「导入本目标题库」得「已加入 1 题」并自动刷新出新题 → 答 `ValueError` 提交得「已按题库答案核对 · 100/100 · 证据类型：题库答案核对」→「完成原任务」按钮出现并点击成功 → 显示「原任务已完成」。落库 `tasks#1 completed`、`outcome_retests#1 passed/100/answer_without_hints=1/evidence_kind=objective_exam`，今日主行动不再指向该复测。双账号：user2 复测列表空、答 user1 的 retest 1 → 404、读 user1 任务评估 → 404。信号以 `innerText` 与数据库为准（流程中首跑引导浮层整屏遮挡，截图不可用；终态截图见 `/root/qa_reform_browser_20270101/reform_final_state.png`，原始文本 `/root/qa_reform_browser_20270101/reform_browser2.json`）。
- **未覆盖**：安卓真机/移动视口、生产数据、真实登录 UI（临时栈用签发 Cookie 注入）。首次复验还暴露：CSV「知识点」填非已确认概念名会新建未确认概念，页面提示「已加入 1 题」但复测仍缺题且无说明——待定。
- 到期缺题：用 `/practice/{task}?evaluation={id}` 打开评估，CSV 导入后重查；只有具备题目的直接复测才带 `retest_id`。
- `test_reform_help.py`：随机展示编号搭配独立声明，首答与复测修前均为 100，修后均不计分。无展示编号保留旧接口，但仍查同用户、题、版本两小时内的帮助。轻提示不算独立，强提示或解析按有帮助处理。无记录不等于证实没看提示。
- `RetestCompletion`：第一方通过后再读原任务、核对目标与版本，用户主动完成；冲突或试点门槛拒绝不自动重写。历史列表不逐条查任务。
- 课后入口只接受显式且有效的目标和直接关联章节的唯一未完成学习或练习任务，排除补救。目标不明、多任务或仅旧版 source_ref 时不猜；不代提交、不保证有题。

## 证据范围与复跑

```sh
cd backend
PYTHONDONTWRITEBYTECODE=1 /root/.venvs/maieutor-m1/bin/python -m pytest -p no:cacheprovider -q --tb=short tests/test_reform_outcome.py --disable-warnings
```

本次 `7 passed, 22 warnings in 34.04s`。测试环境另有 SECRET_KEY 和 pytest-asyncio 配置告警。每例用 tmp_path SQLite、当前 ORM 元数据建表，不验证迁移。复用 `test_first_party_outcome_loop` 的双用户、签名 Bearer、ASGI HTTP 客户端、种子和时钟；只覆盖数据库依赖，不替换认证。推进日期同时对齐补学完成、复测、Today、题面展示时钟。章节自测用固定模型响应测试持久化，不是模型质量验证；观察解析一例关闭可选异步教练任务。未连接生产、未验证真实登录界面或真实等待两天（推送时钟）；浏览器界面链路另见 2027-01-01 复审更新（临时 SQLite 栈，桌面 headless Chromium，非安卓真机）。未对历史记录补算。

## B1｜触发与写入（后端路径相对 `backend/app/`）

1. **未进入任务评估**：`routers/chapter_quiz.py:140–163` 的 `/api/quiz/chapters/{id}/start` → `/attempts/{id}/submit`；`services/chapter_quiz_service.py:594–685` 保存 `ChapterQuizAttempt` 和 `practice.answered`（`chapter_quiz`，`unverified/unknown`）。非正确项按索引落 `Question → WrongQuestion → ReviewSchedule`。这是普通自测，不外推到 challenge/draw。生成或批改失败另有 `generation_failed/grading_failed`，不是答错（静态检查）。
2. **任务输出**：以下相对 `/api/learning/outcomes`。`routers/learning_outcomes.py:173–221,269–411`：GET `tasks/{T}/questions` 取题不等于展示，POST `exposures` 登记题目版本和展示标识，POST `attempts` 校验归属和幂等。`observed` 由 `services/transfer_verification_service.py:1146` 查展示及近期帮助；缺有效展示为 unknown。`services/outcome_attempt_service.py:58–63,109–288` 保存 `OutputEvaluation`，目标经任务关联。无来源为 `needs_question`，有题但无可信答案或非独立为 `awaiting_review`；有答案键且 none 时规则评分 0/100。不能把 NULL 当成 0。
3. **跳过、补救与异常**：通过不补救；0 分或 assisted 且开启自动安排时尝试排期，否则可 POST `evaluations/{E}/remediate`。`services/outcome_service.py:97–235` 校验可选行动、最多两项、用户与目标容量，写带父任务与 `remediation:{E}:{index}` 的 Task 和按用户、评估唯一的 OutcomeRetest。无排期空位 `no_safe_schedule_slot`：手动请求 409，自动分支捕获 ValueError 仅记日志保留评估（静态，不能仅凭没有计划断言未触发）。
4. **缺题与到期**：`services/outcome_question_service.py:455–506` 排除原题、同规范化题面、做过和已预留题，要求答案键和概念交集。无题为 `needs_question/source_required`，有题为 `scheduled`。`outcome_service.py:276–309` 要求存在对应补学且全部完成并有完成时间；有效日期取计划到期日与最后完成日加策略天数两者较晚值。是按日比较，不证明精确间隔 48 小时。`learning_focus_service.py:243–282` 分开处理补学未完、到期有题和到期缺题。`ready` 是时间与补学门槛，不保证有题。
5. **完成与证据**：`routers/learning_outcomes.py:495–545`、`services/outcome_attempt_service.py:298–371,375–562`：POST `retests/{R}/answer` 校验时机和题源，已作答不能覆盖；独立客观结果写事件，投影核对事件、评估/复测来源与概念后写 `LearnerEvidence`，分数归一为 0/1，重算 `UserConceptState`。`services/learner_model_service.py:28–49,210,423` 区分反馈与能力。`outcome_service.py:552–571` 的 `goal_assessment_verified` 不是原任务自动完成或长期掌握证明。

## B2–3｜去标识实测记录

各例独立。A、B 为两个测试账号；A 的目标 G → 任务 T → 章节 H → 已确认概念 C；Q 为原选择题，V 为同概念填空变式；E、R 为评估和复测。下表别名只在单例内关联，未保存令牌或个人数据。

| 测试路径（`test_reform_outcome.py`） | HTTP 观察与持久化核对 |
|---|---|
| `quiz_is_not_a_task_attempt` 两组 | A 在 H 启动 202、回读 ready、提交 200，B 读 404。满分无错题；一错有 A/C 错题和指向该错题的 pending 复习。两者都有自测事件，无 E、R、C 能力记录或状态，G/T 评估关联不适用。 |
| `observed_pass_and_replay` | 开自动安排，A 展示 Q 后答对，observed → none，100/true，E 归 A/T/H/资料，T 属 G。相同请求同结果，改答同键 409；显式补救 `assessment_passed`，无 R，C 一次一次正确，证据事件与 E 一致。 |
| `late_repair_today_variant_and_ownership` | 关自动安排，A/Q 首答 0/false；手动创建一项补学，再调不新增。R 归 A/G/T/E，V 与 Q 的 ID、题面、revision 均不同。B 可读自己的同名题库，读 A 题、提交、读 E、补救、答 R、跳过 R 均 404，B 复测列表空。 |
| 同例：`GET /api/today/primary-action?goal_id=G` | 原到期日后一天仍未补学：`complete_remediation`、抢答 409。PUT `/api/goals/tasks/{补学任务}` 完成，实际到期日重推至完成日后两天；前一天非 `take_retest`、答 409；到期当天 `take_retest` 且指向 R。展示 V 后凭 display_id 答对 200、`goal_assessment_verified`；重放相同、改答 409。连续两次 GET 今天均不再指向 R，历史列表仍为 passed。C 的两条事件分别指向 E/0、R/1，累计两次一次正确，原 T 仍 `in_progress`。 |
| `missing_variant_and_import` | 移除 V，A 答错并补学。到期 R 无题、无建议题，ready=true，未带题提交 422；今天实得 `continue_task`。POST `tasks/{T}/question-bank` 导入同 C 新题后 GET questions 的 suggested_question 对应新 ID，无答案字段；今天改为 `take_retest`，带新题引用作答 passed，今天不再指向 R，C 两次一次正确。 |
| `observed_solution_then_correct_is_feedback_only` | A 先错，再用反馈展示接口记录解析，重新展示同题后正确作答；observed → assisted，分数和通过均 NULL，C 仅保留原错误一次，正确零次。 |
| `assisted_correct_twice_is_not_independent` | 显式 assisted 答对仍待复核，开启自动安排后产生补学和 R；补学到期后 V 答对但 `without_hints=false`，仍 `awaiting_review/unverified`、无分，C 无证据或状态。此例测显式参数，不是点击提示按钮。 |

## 前端入口和缺口（仅源码，路径相对 `frontend/src/`）

- `features/materials/MaterialReader.tsx:2118`、`StudyBar.tsx:229`、`features/learning/EvalDialog.tsx:604` → `ChapterQuizDialog.tsx:87–168,229–231`；另见 `features/lesson/LessonPage.tsx:1556–1586`。普通自测提交不等于任务练习提交，未证实自测结束能直接衔接同概念独立输出。
- `App.tsx:321` 的 `/practice/:taskId` → `features/learning/TaskPracticePage.tsx:22,90–144`，带 retest_id 走 DirectRetest；`services/outcomeApi.ts:162–165` 发 observed。`features/today/TodayPrimaryActionCard.tsx:111–117` 处理 due_retest，`features/roadmap/RoadmapPage.tsx:550` 挂 `GoalOutcomePanel.tsx`，后者 `:156–168,219–234` 支持建议题、部分缺题提示和手贴题面。手贴不等于获得答案键。
- **缺题恢复不显眼**：本例原任务可继续，今天主行动未提示选题。`learning_decision_kernel.py:1088–1095` 的 continue_task 排在 select_retest_question 前。`GoalOutcomePanel` 的专项缺题文案要求 `concept_alignment=unmapped`，不能覆盖本例已映射但题库耗尽的情况。检索 `PracticeBankImport` 仅见组件定义，`importTaskQuestions` 仅见该组件使用及 API 定义，未找到组件挂载点。已验证 CSV 接口恢复，未证明用户从该页面能导入。
- **证据边界**：`learning_outcomes.py:380–385,508–517` 仅在首答 observed 或复测未传 without_hints 时推导帮助状态，显式字段走另一分支，不能把所有客户端上报都说成已由服务端观测。未验真实页面提示可见性、按钮路径、刷新缓存、跨时区或生产历史数据。
