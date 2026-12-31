# 课时内交互式苏格拉底教练（Lesson Tutor）

日期：2026-12-15
状态：开工

## 要解决的问题

课时页目前只有静态讲解 + 章末自测；`AppShell` 在 `/lesson` 隐藏教练悬浮球；讨论课是独立入口的同伴群聊，不跟课程节奏绑定。真缺口是：**课时内一问一答的苏格拉底教练** —— 每次只聚焦一个核心机制，先给 1–2 句引导，再问 1 道题；按回答判定 pass/partial/fail，答对才进入下一个 key point，答不对留在当前点追问。

不做的：
- 不做多智能体群聊，不引入新依赖；
- 不改章末自测（保留现状）；
- 不引入外部知识库/SKILL.md；
- 不改 `lesson_json` 的既有结构；
- 不做旧版本兼容兜底。

## 后端契约

### 表 `lesson_tutor_turns`（迁移 `20261223_108_lesson_tutor`）

一行是一条消息，按 `id` 升序构成会话：

| 字段 | 类型 | 说明 |
|---|---|---|
| id | Integer PK | |
| user_id / material_id / chapter_id | Integer FK CASCADE | 归属 |
| role | String(16) | `assistant` / `user` |
| kind | String(16) | `explain` / `question` / `answer` / `feedback` / `hint` |
| content | Text | 正文/问题/回答 |
| verdict | String(16) nullable | 仅 feedback：`pass` / `partial` / `fail` |
| step | Integer default 1 | 对应本章第 N 个 key_point，1..3 |
| tokens_used | Integer default 0 | 本次调用 tokens |
| model | String(120) | 实际模型 |
| created_at | DateTime default now | |

索引：`(user_id, chapter_id)`、`(user_id, created_at)`。迁移 down_revision = `20261222_107_lesson_discussion`。

### 会话状态

`total_steps = 3`，始终对应 `LessonPack.key_points` 的 3 条；没有 lesson_json 时用通用 3 步 fallback。

- `idle`：无 turns；`step=1`、`question=null`
- `awaiting_answer`：当前有未回答的问题；`step` = 当前步骤；`question` = 最后一条 `kind=question` 的 content
- `completed`：最终反馈（`feedback`, verdict=pass, step=3）之后无新问题；`step=3`、`question=null`

`step` 取最后一条 turn 的 step。`status` 派生：
- 无 turns → idle
- 最后一条是 feedback 且 verdict=pass 且 step==3 → completed
- 否则 → awaiting_answer

### 接口

`GET /api/lessons/chapters/{chapter_id}/tutor` → `LessonTutorOut`：

```json
{
  "chapter_id": 54,
  "status": "idle",
  "step": 1,
  "total_steps": 3,
  "question": null,
  "turns": [
    {"id": 1, "role": "assistant", "kind": "explain", "content": "...", "verdict": null, "step": 1, "created_at": "..."}
  ],
  "today_tokens": 0
}
```

`POST /api/lessons/chapters/{chapter_id}/tutor` → SSE，body `LessonTutorActionIn`：
`{"action": "start"}` / `{"action": "answer", "answer": "..."}` / `{"action": "hint"}`。
- 校验：`answer` action 的 answer strip 后非空且 ≤500 字符（Pydantic 422）。
- 事件：
  - `{"event":"stage","stage":"thinking"}`
  - `{"event":"result","state": LessonTutorOut}`
  - `{"event":"error","message":"教练暂时没接上，请稍后再试"}`（AI 失败/解析失败；不得落半行）
- `start`：若已 idle → 生成第 1 步 explain + question 并落库；若已有会话 → 幂等返回当前状态（不再调 AI）。
- `hint`：取当前未回答问题生成 hint 落库；无待答问题时返回 error 事件，不落库、不调 AI。
- `answer`：无待答问题时返回 error 事件不落库；否则评估回答：
  - 落 user answer 行 + assistant feedback 行；
  - pass 且 step < 3 → 落下一 步 explain + question（step+1）；
  - pass 且 step == 3 → 只落 feedback，不落 question（state=completed）；
  - partial/fail → 留在当前 step，落 explain（简短提示，可为空时不要落）+ 同步骤 follow-up question；
  - AI 调用前 `await db.commit()` 结束读事务；写库用 `lock_user_mutation`。
- 章节必须属于当前用户，否则 404（复用 `_owned_chapter` 语义）。
- 权限/算力：`AIProviderFactory.create_provider(db=db, scenario="review", user_id=user_id)`；模型/语言按 `user_locale`；失败 graceful，不在 SSE 里泄露内部错误。

### AI 契约（`lesson_tutor_ai.py`）

输入 context：chapter_title、objective、key_points（3 条）、terms、summary、原文摘录（截断 6000 字）、step、total_steps、当前问题、最近 8 条历史、用户回答。

出题（start / 下一步）输出严格 JSON：
```json
{"explain": "1-2 句，只讲当前这一个核心机制，≤150 字", "question": "只 1 个问题，≤100 字"}
```
- 只依据课时内容与原文，不编造事实；不在 explain 里直接给出该题答案；
- 问题要能考是否真懂：用大白话复述、或「参数 X 调大/调小会怎样」、或找边界条件；一次只问一个问题；
- 当前步只考 `key_points[step-1]`。

评估输出严格 JSON：
```json
{"verdict": "pass|partial|fail", "feedback": "≤180 字", "next_explain": "≤150 字或空", "next_question": "≤100 字或 null"}
```
- pass：核心正确；若 step<3，next_explain 引到下一个 key point（只讲一个机制）+ next_question；若 step==3，next_question=null、next_explain=""。
- partial：方向对但缺关键条件/因果；fail：错/答非所问/空白。partial/fail 不推进 step，next_question 是同一 key point 的更小追问或换角度问题；feedback 指出对在哪、缺什么，给 1 条线索但不整段倾倒标准答案。
- 解析失败/非法 verdict/空问题 → 重试 1 次；仍失败返回 error，不写库。

## 前端契约

新增组件 `frontend/src/features/lesson/LessonTutorCard.tsx` + `LessonTutorCard.module.css` + `lessonTutorApi.ts`，挂载在课时页「本课自测」之前（仅在有 `chapter` 时）。

入口轻量、只有一层：
- 初始态：卡片标题「教练带学」，一句说明「一次只学一个核心机制，答完再进下一个」，按钮「开始理解检查」。
- 进行中：进度「第 1/3 步」；对话滚动区（explain / question / 用户回答 / feedback / hint 气泡区分角色，assistant 左、user 右）；输入框（textarea，maxLength 500，Enter 提交 / Shift+Enter 换行）+ 按钮「提交回答」「给点提示」。等 AI 时禁用按钮并显示「教练在想…」。
- completed：「本章理解检查通过」+ 一句总结；不显示输入框。
- 错误：inline 一行错误 + 重试按钮，不清空已显示对话。
- 不隐藏/不替换章末自测；不碰 AppShell 悬浮球。
- 样式只用 CSS Modules + 现有 `--mx-*` 变量；按钮必须自带底色/字色，浅色主题（用户主用安卓浅色）与深色都可读；412px 不横向溢出；不新增依赖。
- API 客户端参照 `frontend/src/features/materials/insightApi.ts`，SSE 用 fetch + ReadableStream 读取（参照讨论课 SSE 客户端写法），带 token，区分 `stage` / `result` / `error`。

## 验收

后端（真实输出）：
- `cd backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_tutor.py -q` 全绿
- `tests/test_transaction_ownership_architecture.py` 不得比基线多红（改动前跑基线）
- `cd backend && /root/.venvs/maieutor-m1/bin/python -m alembic heads` 唯一 `20261223_108_lesson_tutor`
- 测例：GET 空态；start 落 explain+question；answer pass 推进 step + 落下一 explain/question；answer partial/fail 留原 step 追问；hint 不改 step；第 3 步 pass → completed 无 question；越权 404；空/超长 answer 422/SSE error；AI 非法 JSON 重试失败不落库。

前端（真实输出）：
- `cd frontend && npx vitest run src/features/lesson/LessonTutorCard.test.tsx` 全绿
- `cd frontend && npx tsc --noEmit` = 0；相关 eslint = 0
- 组件测试覆盖：idle 按钮 → start；answer 提交后渲染 feedback 与新问题；hint；completed 无 textarea；error 保留对话可重试。

总控收尾：真实构建、部署验证（须用户另行批准）、真机 CDP 桌面 1440 + 安卓 412，浅/深主题，交互一次完整 3 步流程；清理 QA 数据；commit 自动，push 等用户 `p`。
