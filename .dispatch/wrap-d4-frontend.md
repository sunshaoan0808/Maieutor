# 任务 WRAP-D4：课时页结课三件套 + 开课空窗期（前端）

## 前置（先读，别猜）

- 计划：`docs/plans/2026-12-14-socratopia-wrapup-plan.md`（Task 4 与 Task 5）
- 后端契约（D3 已实现）：
  - `GET  /api/lessons/chapters/{chapterId}/wrapup` → 200 `{chapter_id, diary_md, group_lines:[{speaker,text}], next_hook, degraded, created_at}`，无记录时 404
  - `POST /api/lessons/chapters/{chapterId}/wrapup?force=false` → 201 同上
- 前端现状：`frontend/src/features/lesson/LessonPage.tsx`（约 1400 行）+ `lesson.module.css`；课时页**没有对话层**，结课后按钮走 `POST /api/lessons/chapters/{id}/complete`。API 客户端风格照 `frontend/src/features/materials/insightApi.ts`（同目录族，看它怎么取 token / 拼 base url / 处理错误）。
- 测试范式：`frontend/src/features/lesson/LessonPage.test.tsx`（先读，照它的 mock 与 render 方式）。

## 要做的事（两件，同一文件主人，避免冲突）

### 1) 结课三件套 `LessonWrapup`

新增 `frontend/src/features/lesson/wrapupApi.ts`：`fetchWrapup(chapterId)`、`generateWrapup(chapterId, {force})`，类型 `WrapupData`。

新增 `frontend/src/features/lesson/LessonWrapup.tsx` + `LessonWrapup.module.css`：

- 三段，从上到下：
  1. **续接点**：`next_hook` 放引用块（左侧竖线 + 稍大字号），前缀「下回」；**不要**做成进度条或 badge。
  2. **自传卡**：标题「这节课我是怎么想通的」；正文 `diary_md`（保留换行，`white-space: pre-wrap`）；右下角一个「改一改」按钮，点了调 `onEditDiary?.(diary_md)`（父级决定跳笔记；本组件不自己造编辑器）。
  3. **同伴群聊**：标题「同伴在聊这节课」；每条一行 `speaker` + 气泡 `text`，逐条淡入（`animation-delay: index*220ms`）。**只读**：不渲染任何 `input/textarea/contenteditable`。底部一行小字「只读 · 同伴在聊你，不是你在说话」。
- 加载态（`generating`）：三阶段文案每 2s 换一句 ——「同伴们在翻这节课的记录…」→「在争你那步错在哪…」→「快聊完了…」，配一个不旋转的省略号动画即可。
- 失败态：一行「同伴没聊起来」+「再聊一次」按钮（触发 `generateWrapup(force=true)`）。
- 无数据（父级没给 chapterId 或 404 且未触发）→ 组件返回 `null`，不占位。
- 样式：**只用 CSS Modules + 现有设计变量**，别引入 UI 库；深浅色都要能看（用 `--` 变量，别写死 `#fff`）。

### 2) 开课空窗期（改 `LessonPage.tsx` 的 generate 等待态）

- 现在是 spinner/干等。改成：阶段文案（3 段，各约 3s，循环到响应回来）+ 顶部计时 `mm:ss`（`useEffect` + `setInterval(1000)`，卸载清理）+ 一句安抚「备一节课要一两分钟，先去倒杯水」。
- **不许**引入新依赖；不许改动生成成功后的既有跳转逻辑。

### 3) 挂载

- `LessonPage.tsx` 里 `complete` 成功回调后：先 `POST wrapup`（生成），期间显示加载态；成功后渲染 `<LessonWrapup data=... />`。
- 已有 wrapup 时（重新进页面）直接 `GET` 展示，不重复生成。

### 4) 测试 `frontend/src/features/lesson/LessonWrapup.test.tsx`

- 群聊区**没有输入框**：`expect(screen.queryByRole('textbox')).toBeNull()`
- 续接点渲染且带「下回」
- `group_lines` 5 条时渲染 5 个气泡
- 加载态第一段文案可见
- 失败态出现「再聊一次」且点击后调用 `generateWrapup`（`vi.fn()` 断言）

## 约束

- 只改/新增：`frontend/src/features/lesson/{wrapupApi.ts,LessonWrapup.tsx,LessonWrapup.module.css,LessonWrapup.test.tsx}`、`LessonPage.tsx`（挂载 + 等待态）、`lesson.module.css`（等待态样式）。
- **禁 docker**、**禁 git commit/push/reset**、禁改后端、禁改 `package.json` 依赖。
- 不改 `LessonPage.test.tsx` 既有断言（如需加，只追加）。

## 验收（贴真实输出）

1. `cd frontend && npx vitest run src/features/lesson/LessonWrapup.test.tsx` → 全绿，贴条数。
2. `cd frontend && npx tsc --noEmit` → 0 error（贴最后几行）。
3. `cd frontend && npx vitest run src/features/lesson` → 不比基线多红（先跑基线写进报告）。

## 报告格式

第一段：你读到的 API 客户端真实写法（文件:行）与 token 获取方式。第二段：改动文件。第三段：验收输出。第四段：偏离说明（没有就写「无」）。
