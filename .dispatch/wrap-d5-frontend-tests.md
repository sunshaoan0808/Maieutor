# 任务 WRAP-D5：补齐前端测试并跑绿（只改测试与本任务新增组件）

## 现状（已写好，别重写实现）

后端已提交（`4142abc`）。前端实现由主 agent 刚写完，**代码已存在，不要改动逻辑**：

- `frontend/src/services/wrapupApi.ts` —— `getChapterWrapup(chapterId)` 404 返回 `null`；`generateChapterWrapup(chapterId, force)`。
- `frontend/src/features/lesson/LessonWrapup.tsx` —— 三块只读（续接点 / 自传 / 同伴气泡），无输入框；无数据时显示「生成结课回顾」按钮。
- `frontend/src/features/lesson/CompleteWaiting.tsx` —— 计时 + 三段阶段文案。
- `frontend/src/features/lesson/lessonWrapup.module.css`
- `frontend/src/features/lesson/LessonPage.tsx` 已接线：完成态底部 `<LessonWrapup chapterId={chapter.id} />`；`complete.isPending` 时 `<CompleteWaiting />`。

## 你要做的三件事

### 1. 修 `src/features/lesson/LessonPage.test.tsx`

现在它 `vi.mock('../../services/lessonApi', ...)` 只桩了四个函数；`LessonWrapup` 会经 `wrapupApi` 发真请求，必须补：

```ts
mocks.getChapterWrapup = vi.fn(), generateChapterWrapup = vi.fn()  // 加到 mocks 里
vi.mock('../../services/wrapupApi', () => ({
  getChapterWrapup: mocks.getChapterWrapup,
  generateChapterWrapup: mocks.generateChapterWrapup,
}))
beforeEach: mocks.getChapterWrapup.mockResolvedValue(null)
```

只加桩，不要改既有断言的语义。若某个既有用例因完成态多渲染了「结课回顾」而断到重复文本，就收紧断言，不要删用例。

### 2. 新建两个测试文件（照 `LessonPage.test.tsx` 的 harness：createRoot + act + QueryClientProvider，`retry: false`）

`src/features/lesson/LessonWrapup.test.tsx`，至少 3 个用例：
- 已有回顾时渲染三块，**断言 `host.querySelector('input, textarea, [contenteditable="true"]') === null`**，且能看到 `next_hook` 原文与每位说话人名字。
- 后端 404（`getChapterWrapup` 返回 `null`）→ 出现「生成结课回顾」按钮；点击后调用 `generateChapterWrapup(chapterId, false)`，并渲染返回内容。
- `degraded: true` → 出现「续接点有一句没在材料里找到出处」这句。

`src/features/lesson/CompleteWaiting.test.tsx`：
- 用 `vi.useFakeTimers()` + `act(() => vi.advanceTimersByTime(9000))` 断言文案从「正在整理这一课的目标与要点」切到「正在批改本课的题目」，再 `+20000` 切到「还在算」；断言秒数文本在走（角色 `status`）。

### 3. 跑门禁，把**真实输出**贴给我

在 `frontend/` 下依次跑：

```
npx tsc -p tsconfig.json --noEmit
npx eslint src/features/lesson src/services/wrapupApi.ts
npx vitest run src/features/lesson
```

三个都必须真跑。红了就改到绿（只改测试或本任务新增的组件，不许改 LessonPage 的既有逻辑去找齐测试）。

## 硬约束

- **禁** `git`（任何子命令）、**禁** `docker`、禁改后端、禁 `npm install` 新依赖（vitest/react 测试栈已装）。
- 不许把真实凭据写进任何文件。
- 不许用 `--force`/跳过测试的方式"变绿"。
- 结束时按此格式回报：三个命令各自的退出码与你看到的关键数字（tsc 错误数、eslint 警告/错误数、vitest passed/failed 数），以及你**实际改动的文件清单**。
