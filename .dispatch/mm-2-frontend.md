# mm-2 前端：心智模型卡片 + 先答后揭晓自测

先读 `/root/Maieutor/docs/plans/2026-12-15-lesson-mental-model.md` 的「前端契约」「前端验收」两节，严格按契约实现，不要自行扩大功能。

## 目标

- 课时页侧栏展示「一句话心智模型」和「先答后揭晓」自测。
- 每条自测默认只显示问题；点击按钮后显示答案，可再次收起；切换章节/重生成后重置展开状态。
- 兼容没有新字段的旧课时包（不渲染空卡片）。

## 文件白名单（只准改这些）

- `frontend/src/services/lessonApi.ts`
- `frontend/src/features/lesson/LessonQuickChecks.tsx`（新增，可选用独立组件）
- `frontend/src/features/lesson/LessonPage.tsx`
- `frontend/src/features/lesson/lesson.module.css`
- `frontend/src/features/lesson/LessonPage.test.tsx`
- `frontend/src/features/lesson/LessonQuickChecks.test.tsx`（新增，可选）

**不许动后端、`LessonTutorCard`、讨论课、章末自测、`AppShell`；需要改白名单外文件就停下在报告里说明。**

## 必须遵守

- **禁止任何 git 命令；禁止打印任何 token/key/连接串；禁止删库/改生产库/禁 docker；只改 `/root/Maieutor` 目录。**
- 类型：`LessonQuickCheck { question: string; answer: string }`；`LessonPack` 加 `mental_model?: string | null`、`quick_checks?: LessonQuickCheck[]`。
- 「一句话心智模型」卡片放在「本课目标」之后，标题用「一句话心智模型」，仅当 `mental_model` 去空白后非空才渲染。
- 「先答后揭晓」卡片放在「3 个要点」之后，仅当 `quick_checks?.length` 时渲染；问题文案可直接展示，答案初始不渲染或不可见，按钮 `aria-expanded` 同步状态，点击展开后再点收起；每条独立展开。切换课时（`chapter.id` 变化）或 lesson 重新生成时重置全部收起（组件 key 或 effect 皆可）。
- 样式必须用现有设计 token，适配浅色/深色主题与安卓 412px；按钮自带背景和文字色；不增加多层跳转、不放大卡片层级；`docW == vw` 不横向溢出。
- 不改 `LessonTutorCard` 位置、接口、Tutor 状态逻辑。

## 验收（报告里贴真实命令尾部）

```bash
cd /root/Maieutor/frontend
npx vitest run src/features/lesson/LessonPage.test.tsx
npx tsc --noEmit
npx eslint src/features/lesson/LessonPage.tsx src/features/lesson/LessonQuickChecks.tsx src/features/lesson/LessonPage.test.tsx src/services/lessonApi.ts
npx vite build
```

`LessonPage.test.tsx` fixture 补 `mental_model` 与 3 条 `quick_checks`，并覆盖：
- 心智模型文案渲染；
- 3 条问题的题干可见、答案初始不在可访问文本中；
- 点击「揭晓答案」（或类似按钮）后显示答案，`aria-expanded=true`；再次点击后答案消失 / 收起；
- 旧课时包（无 `mental_model`、无 `quick_checks`）不渲染这两个空卡片。

若新建 `LessonQuickChecks.tsx`，可同步加组件级测试 `LessonQuickChecks.test.tsx`；不强制。

## 报告格式

1. 改动文件与组件/Props 实际签名；
2. 真实 vitest/tsc/eslint/build 输出尾巴；
3. 偏离本说明处（没有写「无」）与未做/不确定项。
