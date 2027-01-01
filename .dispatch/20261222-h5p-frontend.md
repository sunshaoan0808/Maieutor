# 任务：H5P 互动课件 v1（前端）

仓库：`/root/Maieutor`（React 18 + Vite + TypeScript + @tanstack/react-query + vitest/jsdom）。你**只改前端**（`frontend/`），不碰 `backend/`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker` 命令；禁止读 `.env`、`.env.bak*` 或任何密钥文件。
- 只改下面「允许的文件」，其余一律不动（包括 `issues.md`）。
- 不新增第三方依赖（不要 npm install）；测试命令：`cd /root/Maieutor/frontend && npx vitest run <文件>`，类型检查 `npx tsc --noEmit`。
- 后端由另一路 agent 并行实现，**按下面契约写，不要改后端**。
- UI 口径：手机优先；默认浅色主题为主、但按钮和文字要自带底色/字色在浅/深两套主题都可读（沿用 `lesson.module.css` 里现有 CSS 变量写法，如 `var(--...)`，不要写死黑/白）；界面简洁一目了然，不要多层嵌套。

## 允许改的文件
- 新增 `frontend/src/features/h5p/types.ts`
- 新增 `frontend/src/features/h5p/h5pApi.ts`
- 新增 `frontend/src/features/h5p/H5PPlayer.tsx` + `H5PPlayer.module.css`
- 新增 `frontend/src/features/h5p/H5PSection.tsx` + `H5PSection.module.css`
- 新增 `frontend/src/features/h5p/H5PPlayer.test.tsx`
- 改 `frontend/src/features/lesson/LessonPage.tsx`（只做两件事：import `H5PSection`；在 本课原文 的 `</section>` 后面、`<ImageLightbox ... />` 之后插入 `<H5PSection chapterId={chapterId} />`，不要动其他逻辑）
- 改 `frontend/src/features/lesson/LessonPage.test.tsx`（只加 h5p api 的 mock，保证旧测试绿）

## 后端契约（已在另一路实现）
- `GET /api/h5p/chapters/{chapterId}` → `{ "items": [ { id, title, main_library, source, created_at } ] }`
- `GET /api/h5p/{id}` → `{ id, chapter_id, title, main_library, source, h5p, content, asset_base }`（`asset_base` 形如 `/api/h5p/7/assets`）
- `POST /api/h5p/chapters/{chapterId}/generate` → 同 GET 详情形状（AI 生成，可能 8–30 秒；错误用 `getApiErrorMessage(err, '互动课件生成失败，请稍后重试。')`）
- `POST /api/h5p/chapters/{chapterId}/upload`（multipart 字段 `file`）→ 同 GET 详情形状（422 时 detail 是中文原因，直接展示）
- `DELETE /api/h5p/{id}` → `{ ok: true }`

`h5pApi.ts` 用 `import { apiFetch } from '../../services/apiClient'`，写这些函数：
- `getChapterH5P(chapterId: number)` / `getH5P(id: number)` / `generateH5P(chapterId: number)` / `uploadH5P(chapterId: number, file: File)`（`FormData`，字段名 `file`，`apiFetch(url, { method: 'POST', body: form })`）/ `deleteH5P(id: number)`
- `H5PPackageDetail` 类型（content 用 `Record<string, unknown>` 宽松递归类型 `H5PQuestion` 等）。

## H5P content.json 形状（player 必须吃得下）
`content` 是 H5P 的 content.json：

1) **QuestionSet**（`content.questions` 为数组）：
```json
{
  "intro": "可选导语",
  "progressText": "第 @current 题 / 共 @total 题",
  "passPercent": 60,
  "overallFeedback": [{ "from": 0, "to": 49, "feedback": "..." }, { "from": 50, "to": 100, "feedback": "..." }],
  "questions": [
    { "library": "H5P.TrueFalse 1.8", "params": { ... } },
    { "library": "H5P.MultiChoice 1.16", "params": { ... } },
    { "library": "H5P.Blanks 1.14", "params": { ... } }
  ]
}
```
2) **TrueFalse params**：`{ "statement": "…", "correct": "true"|"false"|true|false, "behaviour": { "enableRetry": true, "enableSolutionsButton": true, "feedbackOnCorrect": "…", "feedbackOnWrong": "…" }, "l10n": { "true": "正确", "false": "错误" } }`
3) **MultiChoice params**：`{ "question": "…", "answers": [ { "text": "…", "correct": true|false, "tipsAndFeedback": { "chosenFeedback": "…", "notChosenFeedback": "…" } } ], "UI": { "checkAnswerButton": "检查", "showSolutionButton": "查看答案", "tryAgainButton": "重试" }, "l10n": { "correct": "正确", "incorrect": "错误", "shouldSelect": "选择一个答案", "shouldSelectOne": "只能选一个" } }`
4) **Blanks params**：`{ "text": "句子中用 *答案* 标空，可多个", "questions": ["*答案*"], "behaviour": { "enableRetry": true, "enableSolutionsButton": true }, "l10n": { "checkAnswer": "检查", "showSolution": "查看答案", "tryAgain": "重试", "correctText": "正确", "incorrectText": "错误" } }`

也允许 `content` 是单题（没有 `questions` 数组，而是 `content.library + content.params` 或直接 `content.params` 带 statement/answers/text）——按 `library`/字段探测降级处理，别崩。

## H5PPlayer.tsx（核心）
Props：`{ content: Record<string, unknown>; assetBase?: string; onCompleted?: (score: number) => void }`。

- 题库化：如果 `questions` 数组存在 → 一次显示一题（卡片），顶部显示 `progressText`（把 `@current`/`@total` 替换成实际数字，没有就用「第 N / M 题」）+ 进度条。单题则直接渲染。
- 三种题型：
  - TrueFalse：显示 statement；「正确 / 错误」两个按钮（文案取 `l10n.true` / `l10n.false`，缺省 正确/错误）；选后立刻判定，显示 `feedbackOnCorrect` / `feedbackOnWrong`，`correct` 兼容字符串 `"true"/"false"` 与布尔。答错且 `enableRetry` 时可重选；`enableSolutionsButton` 时显示「查看答案」（高亮正确选项）。
  - MultiChoice：question + 答案列表（按钮/复选样式，带勾选态）；判分集合比较：选中集合 == correct 集合；若 correct 多于 1 个允许多选，否则单选。点「检查」后：每个选项标注 对/错（选中的错的要标红/提示，未选的正确答案标绿并显示 `notChosenFeedback`），已选项显示 `chosenFeedback`；「查看答案」直接揭示正确答案；「重试」清空本题状态。
  - Blanks：把 `params.text` 用正则拆成 文本 + 空（`*答案*` 标记，转义 `\*` 当普通 `*`；一个空内多个可接受答案用 `/` 或 `::` 分隔）。渲染行内输入框（尺寸随内容，不撑破 412px 手机宽），「检查」逐空判定（trim + 忽略大小写 + 忽略中英文标点差异也可以忽略，但至少要 trim+casefold），正确/错误用 `l10n.correctText/incorrectText` 与输入框边框色区分；「查看答案」填入第一个可接受答案；「重试」清空。
  - 其它 library：显示温和提示「暂不支持该互动题型」（不要让页面崩）。
- 每题判定后记录对/错（一次机会按「检查」/选择的结果算；重试后重新算），点「下一题」前进；最后一题后显示结果页：
  - 百分比得分（correct/total）、答对题数、`overallFeedback` 里命中 from<=score<=to 的 feedback、`passPercent` 达标文案（「通过」/「未通过」）、「重做全部」（清空所有状态）。
  - `onCompleted(score)` 在结果页出现时调一次。
- 切换 package（props.content 引用变了）时自动 reset。
- 安全：不要 `dangerouslySetInnerHTML`；文本按纯文本渲染（可把 `<em>` 等标签剥掉）。
- 无障碍：按钮 `aria-pressed`/`aria-label`，输入框有可读 label。

## H5PSection.tsx（课时页卡片）
Props：`{ chapterId: number }`。
- 用 `useQuery({ queryKey: ['h5p', chapterId], queryFn: () => getChapterH5P(chapterId) })`（照 LessonPage 现有写法）。
- 卡片结构与 `lesson.module.css` 的 `s.card` 卡片一致（自己的 css module，但视觉跟课时页卡片一致：标题 `互动课件 · H5P`，说明一行「把本章内容做成可玩的互动题包」）。
- 空态：一行说明 + 两个按钮：「AI 生成互动课件」和「导入 .h5p」（`<input type="file" accept=".h5p" hidden>`，选文件后上传）。生成按钮 busy 时文案「正在生成…」并禁用，按钮上不要放长说明。
- 有包时：显示最新包（列表按后端返回顺序，第一个）——显示标题 + 类型标签（`source === 'ai' ? 'AI 生成' : '导入'`）；如果 `items.length > 1`，顶部一排小 chip 可切换包；提供「重新生成」「导入 .h5p」两个小按钮（secondary 样式）和「删除」小按钮（`confirm` 后调 deleteH5P 并 invalidate query）。
- 选中包后用 `useQuery(['h5p-detail', id])` 取详情渲染 `<H5PPlayer content={detail.content} assetBase={detail.asset_base} />`；加载时显示 `Skeleton`（从 `../../ui` 导入，跟着现有组件写法）。
- 错误用 `toast.error(getApiErrorMessage(err, '…'))`（`import { Button, Notice, Skeleton, toast } from '../../ui'`，`import { getApiErrorMessage } from '../../services/apiClient'`，`import { tr, trf } from '../../i18n'`），加载失败态在卡片内显示 `Notice` + 重试按钮，不要抛未捕获错误。
- 生成/导入成功后 `queryClient.invalidateQueries({ queryKey: ['h5p', chapterId] })`，并自动选中新包（把新包 id 记到本地 state）。

## LessonPage 接线（只这两处）
- 在 import 区（`LessonQuickChecks` 附近）加：`import { H5PSection } from '../h5p/H5PSection'`
- 在本课原文 `</section>` 之后（`<ImageLightbox ... />` 之后、`{lesson && (<div className={s.cardEntryRow}>...` 之前）加一行：`<H5PSection chapterId={chapterId} />`
- 其余不动。

## 测试（`H5PPlayer.test.tsx`，至少覆盖）
- QuestionSet（3 题：TrueFalse + MultiChoice + Blanks）依次作答：全对 → 结果页显示 100% / 3 题；再点「重做全部」回到第 1 题。
- TrueFalse 错选 → 出现 `feedbackOnWrong` 文案；`查看答案` 可用。
- MultiChoice 少选/错选判错、全对判对。
- Blanks：`*Paris*` 输入 `paris`（小写）判对；点「查看答案」填入 `Paris`。
- 用 `createRoot` + `act` 的方式照 `LessonPage.test.tsx`（不是 @testing-library 也没关系，项目没装 testing-library 就别引入）。
- `LessonPage.test.tsx`：给 `./h5p/h5pApi` 加 mock（`getChapterH5P: vi.fn(async () => ({ items: [] }))` 等），保证旧测试全绿。

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/Maieutor/frontend && npx vitest run src/features/h5p/H5PPlayer.test.tsx src/features/lesson/LessonPage.test.tsx
cd /root/Maieutor/frontend && npx tsc --noEmit
```

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. 测试真实输出（passed / failed / tsc 是否 0 错）
3. 未完成 / 有疑虑的地方（没有就写「无」）
