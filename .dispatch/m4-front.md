# M4 前端切片：教练随行（课时页悬浮抽屉 + 划词问教练 + 学完复盘）

你是前端实现 agent。仓库 `/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`，前端 `frontend/`（React + TS + Vite + tanstack-query + 自研 ui 组件 + CSS Modules）。

## 铁律（违反即失败）

- 禁止 `git commit/push/reset/checkout/stash/rebase`，禁止 `docker` 任何命令，禁止读 `.env`、`.env.*` 或任何密钥文件。
- 只允许改下面白名单文件，越界必须停下来在报告里说明理由而不是动手。
- 不改后端、不加依赖、不新建路由。
- 完成后必须自己跑 `npx tsc --noEmit` 与 `npx vitest run <改动的测试文件>`，把真实输出贴进报告。自述不算数。

## 允许改动的文件（白名单）

1. `frontend/src/features/lesson/LessonPage.tsx`
2. `frontend/src/features/lesson/lesson.module.css`
3. `frontend/src/features/today/TodayPage.tsx`
4. `frontend/src/features/today/today.module.css`
5. `frontend/src/app/shell/AppShell.tsx`（只动第 292 行那处 `/lesson` 判断）
6. `frontend/src/features/companion/CoachOrb.tsx`（只加 `hideLauncher` 开关，不改其他逻辑）
7. `frontend/src/features/lesson/LessonPage.test.tsx`（新增用例）
8. `frontend/src/features/today/TodayPage.test.tsx`（新增用例）

## 现状（已核实，别重复勘察）

- `AppShell.tsx:292`：`{!location.pathname.startsWith('/lesson') && <CoachOrb ready={ready} />}` —— 课时页故意不挂教练球，注释写着「悬浮教练球会压住正文」。
- 因此 `/lesson` 下即使 `askAbout()` 打开快问，也没有宿主渲染抽屉。
- `features/companion/companionStore.ts` 已有现成原语，**不要重写**：
  - `useCompanion.getState().askAbout(topic: string)` → `set({ open: true, mode: 'quick', speech: null, context: topic })`
  - `setContext(v: string | null)`
- `features/coach/SelectionPopover.tsx` 是可复用气泡组件（CoachPage / SourceReaderPanel 已在用），props 见该文件。
- 课时正文不是 `ui/Prose`，是 `LessonPage.tsx` 里按 `ContentBlock{page,text}` 自己渲染的段落；正文容器即划词监听对象。
- 完成卡（`aria-label="本课完成"`）里的「找教练复盘」现在是 `navigate('/coach?chapter=' + chapter.id)`，而 **`/coach` 不认 `chapter` 参数**（CoachPage 只读 `ask` / `context` / `project_id` / `probe`），所以现在点它等于开一个空教练页——这是要修的 bug。

## 要交付的四件事

### 1. `/lesson` 可挂载但不出球

`AppShell.tsx` 改成 `location.pathname.startsWith('/lesson')` 时也给 `CoachOrb` 传 `hideLauncher`（不渲染那个可拖动的球，其余（抽屉、通知、口型）逻辑完全不变），非课时页不传。`CoachOrb` 增加可选 `hideLauncher?: boolean`，为 true 时不渲染启动球（含其拖拽/气泡），但 `open` 时照常渲染 `QuickChat` / `CoachSidePanel`。

### 2. 课时页悬浮「问教练」按钮

- 位置：右下角，`position: fixed`，避开底部安全区（`env(safe-area-inset-bottom)`），尺寸 ≤44px 或不压住正文右侧 8px 内边距。
- 样式：主按钮风格，图标用已引入的 lucide（`Sparkles` 或 `MessageCircle`，需要就新引入一个），`aria-label="问教练"`。
- 行为：点击 → `askAbout(buildLessonContext())`，**不导航、不滚动、不清空阅读位置**。
- `buildLessonContext()` 内容（自己拼成中文短文本，喂给教练当上下文）：
  - 书名（lesson/material 标题，`data` 里已有的字段，别新增接口）
  - 章名 + 「第 N/M 章」
  - 当前可见页码：从已渲染的 `ContentBlock.page` 里取「距离视口顶部最近且已进入视口」的那块的 page
  - 若当前有选中文字，附「选中：<前 300 字>」
- 412px 不许横向溢出，不许遮挡「目录 · N 节」「完成本课」等按钮。

### 3. 划词「问教练」（不跳走）

- 在正文容器上监听 `mouseup` / `selectionchange`（移动端用 `touchend` + `selectionchange` 均可，任选稳定实现）。
- 选中文本 ≥2 字、且选区落在正文容器内 → 在选区附近浮出 `SelectionPopover`，动作只有两条：「问教练」「复制」。
- 「问教练」→ `askAbout('关于这段内容：' + 选中文本(截断 500 字) + '\n（来源：' + 书名 + ' 第 N 页）')`，然后关闭气泡；**禁止 navigate**。
- 气泡在 412px 下不许超出视口左右边界。

### 4. 学完复盘入口带摘要

- 完成卡里的「找教练复盘」改成 `askAbout(复盘 prompt)`：prompt 里带本章标题、本次自测得分（`result.score`）、自测反馈（`result.feedback`，截断 300 字），并以「我刚刚学完这一课，帮我复盘」开头。删掉 `navigate('/coach?chapter=…')`。
- `TodayPage`：若今天有「已完成的章节」（用今日页已有数据，**不要新增接口**；拿不到就用最近一次完成记录，实在没有数据源就跳过这条并在报告里说明），渲染一条复盘入口（样式与现有「到期记忆卡」chip 同族，放同一区域之下）
  - 文案：`复盘 · 第 N 章 <章名>`
  - 点击 → `askAbout(同样的复盘 prompt)`
  - 412px 下不许溢出（沿用 `min-width:0` + `overflow:hidden` + `text-overflow:ellipsis` 的既有做法）

## 测试要求（必须真跑）

- `LessonPage.test.tsx` 新增：
  1. 点「问教练」按钮后 `useCompanion.getState().open === true` 且 `context` 含章名
  2. 「找教练复盘」不再导航（断言不调用 navigate 或 URL 未变），且 `context` 含「复盘」
- `TodayPage.test.tsx` 新增：有完成章节时渲染复盘 chip；无数据时不渲染。
- 跑：
  ```
  cd /root/Maieutor/frontend && npx tsc --noEmit && npx vitest run src/features/lesson/LessonPage.test.tsx src/features/today/TodayPage.test.tsx
  ```
- 注意：`FolioIntro.test.tsx` 有既存失败，与本任务无关，别去修。

## 报告格式

```
改动文件: <逐条>
tsc: <原样输出末 3 行 + exit code>
vitest: <通过/失败数>
四件事逐条: 实现位置(文件:行) + 关键实现说明
未解决/偏离: <如有，直说>
```
