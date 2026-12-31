# Socratopia 借鉴清单 → 我们（对照真实代码后的取舍）

> **For Hermes:** 用 subagent-driven-development 逐任务执行；每个 Task 独立 commit。
> 证据来源：`/root/srlab/socratopia/FINDINGS.md`（18 节，全部 CDP 实测）；本文每条都对照本仓库代码核实过，不是照抄对方文案。

## 0. 清单总表

| # | 对方机制（实测） | 我们的现状（已核） | 决策 |
|---|---|---|---|
| 1 | 结课 Diary 写认知转折 | 已做 `lesson_wrapups.diary_md`（415 字实测） | **已吸收** |
| 2 | 结课同伴群聊 5–7 条只读 | 已做 `group_lines`（实测 6 条、两角色交替） | **已吸收** |
| 3 | 收尾指定下回续接点 | 已做 `next_hook` + `degraded` 标注 | **已吸收** |
| 4 | 制卡张数可选 + 成本预期管理 | 已做 `count` 1–5 + `available`/`skipped` | **已吸收** |
| 5 | 打字卡顿根因是过宽样式 | 已量：每字 ~1.8ms 布局，非瓶颈 | **已测，不抄** |
| 6 | 开课等待「有节奏的空窗」：阶段文案 + 计时 + 一句安抚 | `LessonPage.tsx:1212` 只有 `正在生成…` 按钮文案，无阶段/计时 | **真缺口 → T1** |
| 7 | 卡住时「苏格拉底锦囊」：三条主意，每条给「做什么 + 课上看到什么 + 开头半句」，点一条只填半句 | `features/coach/SideThreadDrawer.tsx:361` 只有「选一个快捷追问」静态列表 | **真缺口 → T2** |
| 8 | 卡片可朗读 / 循环（Play · Loop） | `features/cards/*` 无朗读；`useSpeech` 只在 `features/materials` | **真缺口 → T3** |
| 9 | 反打卡叙事：「No schedule, no streaks, no pressure」「Reading position is not a measure of mastery」 | `features/progress`、`features/mastery` 无任何声明文案 | **真缺口 → T3** |
| 10 | 课文里内嵌【查证】段，假定读者身边有 AI | 课时页有悬浮「问教练」(`LessonPage.tsx:1248`)，但正文内无「此处可查证」锚点 | **已落地（T4，`20fbebf`）** |
| 11 | 长期记忆：翻这本书每节课记录，缺了就直说「还没细讲」 | 无跨章记忆检索；`degraded` 只标「没找到出处」 | **缓**（独立立项） |
| 12 | 消息级 Roll back / Edit dialogue | 我们课时页无对话层，只有 coach 侧栏 | **不采纳** |
| 13 | 手办 / 抽签 / 荣誉等级 / 结课证书 / 宠物孵化 | 无 | **不采纳**（与学习工具定位无关） |
| 14 | 学习报告邮件 / 每日推送 | 无 | **不采纳**（且用户反感推送） |

## Task 1: 开课空窗期（T1）

**Objective:** 生成本课讲解的 10 秒里给出节奏感，而不是一个转圈。

**Files:**
- Modify: `frontend/src/features/lesson/LessonPage.tsx`（`generate.isPending` 分支，1212 行附近）
- Create: `frontend/src/features/lesson/GeneratingStages.tsx` + `lesson.module.css` 追加 `.genStage*`
- Test: `frontend/src/features/lesson/GeneratingStages.test.tsx`

**要求（不做假进度条）:**
1. 三阶段文案按真实耗时分档：0–3s「正在读这一章的原文」→ 3–8s「在把要点理成顺序」→ 8s+「还在写，再等一会儿」。
2. 一个**真实秒表**（从点击开始计），不是百分比。
3. 一句安抚：「这一步要十几秒，不用刷新」。
4. `prefers-reduced-motion` 下不动画；文案走 `tr()`，中英都要。
5. 生成完成后组件卸载，计时器必须清理（`useEffect` cleanup），测试要覆盖。

## Task 2: 苏格拉底锦囊（T2）

**Objective:** 学生卡住时，给三条**可执行**的主意，点一条只把开头半句填进输入框。

**后端：**
- Create: `backend/app/services/coach_hints_service.py`（结构参考 `lesson_wrapup_ai.py`：pydantic 校验 + `parse_json` + `wrap_untrusted_context`）
- Modify: `backend/app/routers/coach.py`（新增 `POST /api/coach/hints`）
- Modify: `backend/app/schemas/coach.py`
- Test: `backend/tests/test_coach_hints.py`

**契约:**
```json
POST /api/coach/hints {"chapter_id": 39, "situation": "可选，学生原话"}
→ 200 {"hints": [{"title": "它理解偏了", "why": "课上你说…", "starter": "我想确认一下，"}]}
```
- 三条，`title` 必须来自固定集合：`理解偏了` / `还缺一块` / `连上旧知` / `考考它`。
- `starter` 是**半句**（≤20 字），以逗号或冒号结尾，不能是完整句子。
- 证据只用本课 `LessonPack` + 本章错题；**不许编造课上说过的原话**，无据时 `why` 写「这节课还没讲到这块」。
- 模型失败返回 502，不落半条。

**前端：**
- Modify: `frontend/src/features/coach/SideThreadDrawer.tsx`（快捷追问下方加「卡住了？」入口）
- Modify: `frontend/src/services/coachApi.ts`
- Test: `frontend/src/features/coach/SideThreadDrawer.test.tsx`

**交互:**
1. 点「卡住了？」→ 出现三条主意（标题 + 一句 why + 开头半句）。
2. 点某条 → **只把 `starter` 填进输入框**（`value=starter`，光标在末尾），不自动发送。
3. 「换一组」重新请求；一次都没拿到可用主意时不显示消耗提示。

## Task 3: 卡片朗读 + 反打卡话术（T3）

**Objective:** 卡片能听、能循环；进度/卡片页去掉「打卡味」。

**Files:**
- Modify: `frontend/src/features/cards/StudySession.tsx`（加「朗读」按钮，复用 `features/materials/useSpeech.ts`）
- Modify: `frontend/src/features/cards/CardsPage.tsx`（空态加一句「没有排期，也没有连续天数」）
- Modify: `frontend/src/features/progress/*` 或该路由的头部（加「阅读位置不等于掌握」）
- Test: 对应 `*.test.tsx` 各加一条断言

**要求:** 朗读在 `speechSynthesis` 不可用时按钮**隐藏**（不要在无头/无语音环境留下死按钮）；循环开关默认关；两处文案走 `tr()`。

## Task 4: 课文【查证】锚点（T4，已落地 `20fbebf`）

> 2026-12-15 复核：`LessonPage.tsx` 正文段落末尾已有轻量按钮「问教练」，复用 `askCoach` 并只带本段最多 300 字 + 章节 id；`LessonPage.test.tsx` 覆盖。生产 CDP 1280/390 真点通过（123 个锚点，面板打开，上下文标签正确，无横向溢出）。

正文段落末尾给一个轻量「这里可以去问教练」的小按钮，文案不说教，点击走现成 `askCoach`。**本任务最后做，T1–T3 落地后再评估是否值得。**

## 验收口径（全部要有真实输出）

- `tsc=0` / `eslint=0` / 全量 `vitest` 全绿 / `vite build` 通过；后端 `pytest` 相关文件全绿。
- 每个任务至少一条**真机 CDP** 证据（390 + 1280），读真实 DOM 文本与几何，不接受「我觉得好了」。
- 新增模型调用（T2）必须真跑一次，贴出真实返回 JSON（可截断字段，但要能看出三条都合法）。

## 明确不做

证书、手办、宠物、荣誉等级、学习报告邮件、群聊讨论课（翻书/联网）、长期记忆检索、消息回滚重做。
