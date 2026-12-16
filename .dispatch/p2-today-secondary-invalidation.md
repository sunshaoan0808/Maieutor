# P2 今日页次要面板按需加载 + PUT 精准失效

仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`。只读/改写下面列出的文件；**禁止任何 git 操作、禁止 docker、禁止读取 `.env*` 或密钥文件、禁止跑全量测试**。后台有全量后端回归在跑，不要运行后端 pytest；不要改 `useTodayData.ts`、`queryClient.ts`、其他 feature、`.dispatch/`、`issues.md`。

## 目标 A：次要面板按需加载

只改 `frontend/src/features/today/TodayPage.tsx`（必要时改同目录 `today.module.css`）：

- 将以下**首屏核心之外**的组件改成 `React.lazy` + `Suspense`，首屏骨架保持与当前视觉一致，不能造成布局跳动：
  - `StudyHeatmap`（侧栏，当前 `loading={!data.secondaryReady || heatmap.isLoading}`）
  - `EvidencePanel`（右侧「依据」抽屉；lazy 后如无法稳定使用，可保留但必须在报告中说明原因）
  - `EvalDialog`（只在 `evalTask` 打开时挂载；建议只有 `evalTask` 非空时才渲染 lazy 组件，避免首屏加载弹窗 chunk）
- 不要 lazy 这些首屏/关键路径：`CourseCard`、`TodayTasksCard`、`TodayDataNotices`、`CoachSuggestion`、`Drafts`、`LearningHandoff`、`TopHeader`、任务行。
- 每个 lazy 组件用合适的 `Skeleton` / 空 fallback；`EvidencePanel` 被 `usePageChrome` 用作 aside 时，fallback 不能是 `undefined`，必须仍是合法 ReactNode。
- 确保 `tsc` 和现有 `TodayPage.test.tsx` 通过；不得为了通过测试删掉原有行为。
- 不要为了让 lazy 生效而改 Vite 配置；`React.lazy` 会自动产生 chunk（Vite build 由主控验收）。

## 目标 B：PUT 后精准失效

`TodayTasksCard.toggleGoalTask` 当前在 `updateGoalTask` 成功后执行：

```ts
await Promise.all([
  qc.invalidateQueries({ queryKey: qk.dailyTasks(data.today) }),
  qc.invalidateQueries({ queryKey: qk.dashboard }),
  qc.invalidateQueries({ queryKey: qk.goalContext() }),
  qc.invalidateQueries({ queryKey: ['plans'] }), // 过于宽泛
])
```

改为只失效真正受这次状态更新影响的 query：

- 保留 `qk.dailyTasks(data.today)`、`qk.dashboard`、`qk.goalContext()`。
- 把 `['plans']` 改成今天这一份计划：`['plans', 'day', data.today]`。
- 不要修改全局 `invalidateToday`（其他页面还在用）；本单只处理这一处 PUT 后续路径。
- 同文件其它 `['plans']` predicate / `onPlanSaved` 行为保持原样，除非它明显会触发全量 plans 重取；改动前用代码事实说明。

## 测试要求

- 在 `frontend/src/features/today/TodayPage.test.tsx` 补一个精准失效断言（若现有测试环境无 QueryClient spy，可用最小 mock/现有 harness；至少断言成功后不再 invalidate 根 `['plans']`，而是 `['plans','day',data.today]`）。
- 现有测试必须全绿，不得删掉原本覆盖。
- 在 `frontend/` 下执行：

```bash
npx vitest run src/features/today/TodayPage.test.tsx
npx tsc --noEmit
npm run lint
```

不要跑 `npm run build`、不要跑全量 vitest。最终回答列出改动文件、命令真实结果（数量/exit）、lazy 后预计减少的首屏 chunk（可用 `wc -c` 对照现有 `dist/assets/TodayPage-*.js`，不要编造），以及精准失效具体 query key；不要声称 git 提交。
