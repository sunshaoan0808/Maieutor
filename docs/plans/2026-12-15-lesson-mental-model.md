# P1：课时心智模型 + 每要点「先答后揭晓」自测

日期：2026-12-15
状态：派单中

## 目标

在课时讲解包里增加两项可验收的学习脚手架：

1. **一句话心智模型**：`mental_model`，用 1–2 句话讲清本课最核心的机制/因果，不复述 summary。
2. **先答后揭晓自测**：`quick_checks` 固定 3 条，与 `key_points` 一一对应；每条含 `question`（要求学习者解释/预测/应用，不是是/否题）和 `answer`（2–3 句揭晓解析，必须能在章节原文找到依据）。前端默认只显示问题，点击「先想一想，揭晓答案」后才显示解析，可再次收起。

不改表结构，继续存 `chapters.lesson_json`；不引入外部知识库框架；不改 Tutor/讨论课/章末自测/记忆卡逻辑。

## 数据契约

后端 `LessonPack`（`backend/app/schemas/lesson.py`）：

```python
class LessonQuickCheck(BaseModel):
    question: str
    answer: str

class LessonPack(BaseModel):
    ...
    mental_model: Optional[str] = None
    quick_checks: List[LessonQuickCheck] = Field(default_factory=list, max_length=3)
```

- 新增字段在响应模型中必须带默认值，保证库里尚未重生成的旧课时包仍可正常 GET。
- `lesson_pack.py` 的 AI 生成 schema（`_GeneratedLesson`）必须**强制要求** `mental_model` 和恰好 3 条 `quick_checks`，缺项/数量不对按生成失败重试一次后报错。
- `quick_checks[i]` 对齐 `key_points[i]`。
- Prompt 要求同语言输出、严格 JSON、每条答案有原文依据、不要编造。

## 后端验收

- `backend/tests/test_lesson_pack.py`（新增）：
  - 正常生成返回 `mental_model` 与 3 条 `quick_checks`，顺序与 `key_points` 一致；
  - AI 少给 `quick_checks` / 只给 2 条 / 缺 `mental_model` → 重试 1 次后抛 `ValueError("课时包生成失败")`；
  - prompt 包含 `mental_model`、`quick_checks` 契约且明确「恰好 3 条、对齐 key_points」。
- `backend/tests/test_lessons_api.py`：`LESSON_JSON` 夹具和断言补齐新字段；旧格式（无新字段）仍可被 `LessonPack` 解析。
- 命令：`cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_pack.py tests/test_lessons_api.py -q`

## 前端契约

`frontend/src/services/lessonApi.ts`：

```ts
export interface LessonQuickCheck { question: string; answer: string }
export interface LessonPack {
  ...
  mental_model?: string | null
  quick_checks?: LessonQuickCheck[]
}
```

`LessonPage.tsx` 右侧栏：

- 在「本课目标」下新增「一句话心智模型」卡片（仅当 `lesson.mental_model` 非空）；文案直接展示，不加多层跳转。
- 在「3 个要点」下新增「先答后揭晓」卡片（仅当 `lesson.quick_checks?.length`）；每条显示问题，答案默认不渲染/不可见，按钮 `aria-expanded`，点击后显示解析并允许收起；切换章节或重新生成后状态重置。
- 新组件可独立放 `frontend/src/features/lesson/LessonQuickChecks.tsx`，样式加到 `lesson.module.css`；必须适配浅色/深色主题、桌面与安卓 412px 无横向溢出，按钮自带背景与文字色。
- 不改 Tutor 卡片位置与现有入口层数。

## 前端验收

- `frontend/src/features/lesson/LessonPage.test.tsx` 补齐 `lesson` fixture 新字段，并覆盖：
  - 渲染心智模型文案；
  - 3 条问题可见、答案初始不可见/不在可访问文本中；
  - 点击揭晓显示答案，再次点击收起；
  - 旧课时包没有新字段时不渲染空卡片。
- 可选新增 `LessonQuickChecks.test.tsx` 做组件级测试。
- 命令：
  - `cd /root/Maieutor/frontend && npx vitest run src/features/lesson/LessonPage.test.tsx`
  - `npx tsc --noEmit`
  - `npx eslint src/features/lesson/LessonPage.tsx src/features/lesson/LessonQuickChecks.tsx src/features/lesson/lesson.module.css src/features/lesson/LessonPage.test.tsx src/services/lessonApi.ts`（eslint 不查 css 就略过）
  - `npx vite build`

## 总控上线验收（实施完成后）

1. 论文 6 讲（54–59）重新生成 lesson pack，确认每讲有 `mental_model` + 3 条 `quick_checks`。
2. 真机 CDP 桌面 1440 + 安卓 412px 浅色主题：心智模型展示、问题先答后揭晓、无横向溢出。
3. 数据清理：不污染生产学习记录；验收只重生成既有课时包。
