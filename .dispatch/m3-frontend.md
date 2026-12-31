# 任务：启元 M3 复习闭环（前端）

仓库：`/root/Maieutor`（React 18 + Vite + TS + react-query）。你**只改前端**，不碰 `backend/`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash`；禁止 `docker`；禁止读 `.env`、密钥文件。
- 只改下面「允许改的文件」。
- 后端接口由另一个 agent 并行实现，**按本文件的契约写**，不要自己改后端、不要等它。
- 文案中文；样式沿用现有 CSS 变量（`--mx-*`），**不要引入新依赖**。

## 允许改的文件
- `frontend/src/features/today/TodayPage.tsx`
- `frontend/src/features/today/today.module.css`
- `frontend/src/services/reviewApi.ts`（不存在就新建）
- `frontend/src/features/lesson/LessonPage.tsx`
- `frontend/src/features/lesson/lesson.module.css`
- `frontend/src/services/lessonApi.ts`

## 后端契约（已定，照写）

1. `GET /api/review/summary` →
```ts
{ cards_due: number; wrong_due: number; tasks_due: number;
  items: { kind: 'card' | 'wrong' | 'task'; id: number; title: string; due_at: string | null }[] }
```
2. `POST /api/lessons/chapters/{chapterId}/cards` → `{ created: number; cards: { id: number; front: string; back: string }[] }`

用仓库现有 `apiFetch`（`frontend/src/services/http.ts` 或同类，先 grep 确认 import 名）发请求，**不要**手写 fetch。

## 要做的两件事

### 1. 今日页「到期复习」分三项
现在 `TodayPage.tsx` 底部只有一个 `reviewStrip`：「有 N 项到期复习内容等待巩固 / 去复习」。

改成三项分别显示，只在对应计数 > 0 时出现：
- **到期记忆卡 N 张** → `Link to="/anki"`
- **错题 N 道** → `Link to="/wrong-questions"`
- **复习任务 N 条** → `Link to="/review"`

要求：
- 计数来自 `GET /api/review/summary`（react-query，`qk` 前缀沿用现有写法）；接口失败时**回退**到现有的 `due_review_count`（不要把已有功能弄丢）。
- 手机端 412px 不横向溢出：一行一个 chip，行内「图标 + 文案 + ChevronRight」，文案 `flex:1 1 auto; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap`。
- 三项全为 0 时整块不渲染（保持现在的行为）。

### 2. 课时页「学完 → 生成记忆卡」
`LessonPage.tsx` 的「完成本课」成功后（现有完成逻辑别改），在完成态卡片里加一个按钮：
- 文案 `生成记忆卡`
- 点击 `POST /api/lessons/chapters/{chapterId}/cards`，成功弹现有 toast：`已生成 {created} 张记忆卡`（`created === 0` 时提示 `这些卡片已经生成过了`）
- 进行中禁用 + `生成中…`；失败用现有错误 toast。
- 生成过的口语化提示即可，不要新增路由跳转。

## 交付前必须自己跑（真实输出贴报告）
```bash
cd /root/Maieutor/frontend
npx tsc --noEmit
npx vitest run src/features/today src/features/lesson
```
- 现有测试若因文案变化失败，**改测试断言**而不是删测试。
- 412px 不溢出靠 CSS 保证，不需要你自己跑浏览器。

## 报告格式（最后一条消息）
1. 改动文件清单 + 每个文件做了什么
2. `tsc` 与 `vitest` 真实输出（错误数 / 通过数 / 耗时）
3. 未完成/有疑虑的地方（没有就写「无」）
