# 20261227-w5 前端：课程页任务直达课时、评估标题与掌握口径

工作目录：`/root/wt-maieutor-w5`（git worktree，分支 fix/20261227-w5）
禁止：任何 git 命令、docker 命令、改白名单之外的文件。

## 白名单
- frontend/src/features/courses/CourseDetailPage.tsx（及其测试）
- frontend/src/features/courses/CourseCard.tsx（及其测试）
- frontend/src/features/courses/roadmap/RoadmapMap.tsx（及其测试）
- 上述页面引用的同目录 css module

## 背景（已实测）
1. 课程学习路线 16 个任务现在无任何单任务入口，只有整块"继续学"；后端 goal tasks 将返回每个 task 的 `chapter_id`（已回填数据，另有后端回退），应该在每行提供直达课时的链接。
2. 课程评估页"课程目标"下第一行显示课程名，和目标标题重复，看起来像重复标题，请核对并修掉这处重复展示（只保留真实目标标题）。
3. 学习路线节点 "已验证 X/56 节点" 与页头 "已学 11/56 章" 语义不同容易误导，把 "已验证" 改为 "已掌握（自测通过）" 之类的清晰措辞，并加 title/说明（不改变统计口径）。

## 必须实现
1. **任务直达课时**：CourseDetailPage 的任务列表里，当 task.chapter_id 存在时，标题或行尾按钮渲染 `Link` 到 `/lesson/{goalId}/{chapter_id}`（真实路由核对 App.tsx，可能是 /lesson/:goalId/:chapterId），aria-label 含"去学这一讲"；chapter_id 为 null 的任务保持不可点。不要把整行变成只剩按钮。
2. **评估目标标题重复**：定位并修复重复渲染（如果实际是后端/其他文件问题，不要越界改，报告说明）。
3. **掌握文案**：RoadmapMap 的 "已验证" 改为 "已掌握"（或 "自测已掌握"），保留原数字统计，补充说明"需通过自测"。
4. **CourseCard**：后端 next-action 已统一为今日主行动；确认 CourseCard 展示不会与主行动冲突，如果它仍自己拼"复习"文案且会误导，按 nextAction 字段展示即可，不做额外接口。
5. **测试**：CourseDetailPage 测试覆盖有 chapter_id 时渲染链接且 href 正确、无 chapter_id 不渲染；RoadmapMap/CourseCard 相关断言更新。跑 `cd frontend && npx vitest run <相关测试>` 和 `npx tsc --noEmit`。

## 交付
中文简报：改动点、测试真实输出、tsc 结果。不要大段 diff。
