# P2 课时页 bundle 前端切片

仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`。只读/改写下面列出的文件；**禁止任何 git 操作、禁止 docker、禁止读取 `.env*` 或密钥文件、禁止跑全量测试**。后台已有一个全量后端回归在跑，不要运行后端 pytest。不要改 `LessonWrapup.tsx`、`queryClient.ts`、其他 feature、`.dispatch/`、`issues.md`。

## 背景与后端契约

后端同批正在实现：

`GET /api/lessons/chapters/{chapter_id}/bundle`

```json
{
  "lesson": { "...": "与现有 LessonDetail 完全一致" },
  "wrapup": null,
  "highlights": { "items": [] },
  "annotations": { "items": [] },
  "bookmarks": { "items": [] }
}
```

- `wrapup` 没有生成时为 `null`；存在时与现有 `getChapterWrapup` 返回对象一致。
- marks 三个字段与现有 `listHighlights` / `listAnnotations` / `listBookmarks` 的返回形状一致（`{items: [...]}`），是当前用户该材料全部记录（不是只当前章节）。
- 课时页首次打开只应该发这一个请求，不再单独请求 lesson / wrapup / marks 三个列表。

## 目标

把 `LessonView` 的首屏课时数据改为一次 bundle 请求，并继续复用现有 query cache key，避免改动子组件和 mutation 语义：

- 在 `frontend/src/services/lessonApi.ts`：
  - 新增 TS 类型 `LessonBundleResponse`（复用 `LessonDetail`、`LessonWrapup`、`HighlightListResponse`、`AnnotationListResponse`、`BookmarkListResponse`）。
  - 新增 `getLessonBundle(chapterId: number): Promise<LessonBundleResponse>`；`getLesson` 保留。
- 在 `frontend/src/features/lesson/LessonPage.tsx`：
  - `LessonView` 顶层的主查询仍使用 `qk.lesson(chapterId)`，但 `queryFn` 改为调用 `getLessonBundle(chapterId)`；返回 `bundle.lesson`。
  - 在 bundle 返回后、resolve 之前，用 `qc.setQueryData` 预填以下现有 key（这是关键，保证子组件和 marks 查询不重复发请求）：
    - `['lesson-wrapup', chapterId]` ← `bundle.wrapup`
    - `['lesson-marks', 'highlights', bundle.lesson.chapter.material_id]` ← `bundle.highlights`
    - `['lesson-marks', 'annotations', materialId]` ← `bundle.annotations`
    - `['lesson-marks', 'bookmarks', materialId]` ← `bundle.bookmarks`
  - 仅当 `material_id != null` 时预填 marks；不要让 `undefined` 写入 cache。
  - 保持现有 `generate` / `complete` / `generateCards` 的 `setQueryData(qk.lesson(...))` 和 invalidate 行为不变；`LessonWrapup` 子组件仍可读 `['lesson-wrapup', chapterId]`。
  - 不改变 `data` 的用法、不用改 `data?.chapter` / marksQuery 的 enabled 条件；仍由 material_id 驱动。
- 兼容错误：bundle 失败时主查询报错，行为与旧 getLesson 失败一致，不吞错。

## 测试要求

- 更新 `frontend/src/features/lesson/LessonPage.test.tsx` 的 mock：mock `getLessonBundle`，保留必要的旧 mock；新增/调整断言：
  1. 正常渲染时 `getLessonBundle` 被调用一次，`getLesson`/`listHighlights`/`listAnnotations`/`listBookmarks`/`getChapterWrapup` 在首次渲染路径没有被调用（若 wrapup subcomponent 的行为导致确有调用，必须说明并修正预填逻辑，不能掩盖）。
  2. bundle 的 wrapup 为 null 时页面仍正常。
  3. lesson 内容、marks、进度仍正常渲染。
- 不要删除覆盖旧行为的测试；如旧测试 mock 方式无法复用，最小改动更新。
- 在 `frontend/` 下执行并确认全绿：

```bash
npx vitest run src/features/lesson/LessonPage.test.tsx src/features/lesson/LessonWrapup.test.tsx
npx tsc --noEmit
```

不要跑 `npm run build`、不要跑全量 vitest。最终回答列出改动文件、两条命令真实结果与数量、以及对「首次仅 1 个请求」的实际证据；不要声称 git 提交。
