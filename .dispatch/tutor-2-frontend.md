# tutor-2 前端：课时内交互式苏格拉底教练卡片

先读 `/root/Maieutor/docs/plans/2026-12-15-lesson-tutor-plan.md` 的「前端契约」「验收」两节，严格按契约实现。

## 目标

课时页里加一个轻量、一层的「教练带学」卡片：开始 → 看 explain + question → 自由回答 → pass 才进下一步（共 3 步）→ completed。不新增跳转页面、不隐藏章末自测、不碰 AppShell 教练悬浮球。

后端接口（由另一单并行实现，按契约写客户端，不要改后端）：
- `GET /api/lessons/chapters/{chapterId}/tutor` → `{chapter_id, status: 'idle'|'awaiting_answer'|'completed', step, total_steps, question, turns:[{id,role,kind,content,verdict,step,created_at}], today_tokens}`
- `POST /api/lessons/chapters/{chapterId}/tutor` body `{action:'start'|'answer'|'hint', answer?:string}` → SSE：
  - `{"event":"stage","stage":"thinking"}`
  - `{"event":"result","state": 同 GET 响应}`
  - `{"event":"error","message":"教练暂时没接上，请稍后再试"}`

## 文件白名单（只准改这些）

- `frontend/src/features/lesson/LessonTutorCard.tsx`（新增）
- `frontend/src/features/lesson/LessonTutorCard.module.css`（新增）
- `frontend/src/features/lesson/lessonTutorApi.ts`（新增）
- `frontend/src/features/lesson/LessonTutorCard.test.tsx`（新增）
- `frontend/src/features/lesson/LessonPage.tsx`（仅挂载 `<LessonTutorCard chapterId={chapter.id} />`，放在 `<SelfTest ... />` 之前）

**不许动其他文件**；不改 `lesson.module.css`（用独立 CSS Module）；不改 `AppShell.tsx`；不新增依赖；需要改白名单外文件就停下报告。

## 必须遵守

- **禁止任何 git 命令；禁止打印任何 token/key/连接串；禁止删库/写生产库/禁 docker；只改 `/root/Maieutor` 目录。**
- API 客户端先读 `frontend/src/features/materials/insightApi.ts` 与 `frontend/src/features/recess/groupChatApi.ts`：token 获取、base url、错误处理、SSE fetch + `getReader()` 解析都照现有写法，不另造一套。
- UI 文案中文、简洁直接；不堆术语。
- 初始态只显示标题 + 一句说明 + 「开始理解检查」，不展示空对话区。
- 进行中：进度「第 N/3 步」；对话区按 turns 渲染：
  - assistant `explain`、`hint` 左侧静音气泡；`question` 左侧主气泡（稍醒目）
  - user `answer` 右侧气泡
  - assistant `feedback` 左侧气泡，按 verdict 显示小标签「过了 / 还差一点 / 再想想」
  - 每次更新后滚到对话区底部（`useEffect` + ref；注意不要滚整页）
- 输入区：Textarea `maxLength=500`，placeholder「用自己的话回答」，Enter 提交 / Shift+Enter 换行；按钮「提交回答」（空/提交中禁用）与「给点提示」（提交中禁用）。等 AI 时显示「教练在想…」。
- completed：显示「本章理解检查通过」+ 一句「三个关键点都过了，可以去做本课自测」，不显示输入框/按钮。
- error：inline `Notice` 或一行文字 + 「重试」按钮；**不清空已有对话**，重试重发上一次 action（answer 时保留原文）。首次 GET 失败也一样可重试。
- 打开页面时 GET：idle 显示入口；awaiting_answer 直接恢复已有对话和输入框；completed 直接显示通过态。
- 样式：CSS Modules + 现有 `--mx-*` 变量；**浅色主题为主**（用户主力安卓浅色），深色也要可读；按钮自带底色/字色，别只靠边框；卡片 `min-width:0`，长文本 `overflow-wrap:anywhere`，412px 不横向溢出；动效轻微且尊重 `prefers-reduced-motion`。
- 测试（vitest，先读 `LessonPage.test.tsx` 的 mock/render 写法）：
  - idle：按钮可见，点击后调用 POST start 并渲染 explain/question
  - awaiting：输入答案点击提交，渲染新 feedback 与下一步问题；空答案不能提交
  - hint：点击后渲染 hint
  - completed：显示通过态，`queryByRole('textbox')` 为 null
  - error：保留原对话并显示可重试

## 验收（先在报告写基线，再贴真实输出）

```bash
cd /root/Maieutor/frontend
npx vitest run src/features/lesson/LessonTutorCard.test.tsx
npx tsc --noEmit
npx eslint src/features/lesson/LessonTutorCard.tsx src/features/lesson/lessonTutorApi.ts src/features/lesson/LessonPage.tsx
npx vitest run src/features/lesson
```

## 报告格式

1. 你读到的 API/SSE 真实写法（文件:行）；
2. 改动文件列表；
3. 验收真实输出（条数/错误数）；
4. 偏离说明（没有写「无」）；未做/不确定项。
