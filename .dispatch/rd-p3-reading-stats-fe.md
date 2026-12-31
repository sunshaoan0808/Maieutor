# RD-P3-FE 阅读统计前端切片（心跳上报 + 统计卡）

仓库：`/root/Maieutor`，前端目录 `frontend/`。后端已提交：
- `POST /api/reading/heartbeat`，body `{ material_id: int, seconds: int(1..180), mode?: "text"|"pdf"|"epub" }`
  返回 `{ material_id, duration_seconds, started_at, ended_at }`；间隔 ≤120s 的连续心跳会续接同一段（服务端会累加 seconds）。
- `GET /api/reading/stats?days=30`（1..90），返回
  `{ days, time_zone, today_seconds, window_seconds, streak_days, peak_hour: int|null, hourly: number[24], daily: [{date:"YYYY-MM-DD", seconds}] }`
- 两个接口都需要登录态（走既有 `apiFetch`）。

## 铁律
- 禁止执行任何：`git`、`docker`、`npm install`、写入 `.env*` 或密钥文件。
- 只允许修改/新增下面列出的文件，不要碰其他任何文件。
- 代码风格跟随现状：TS 严格模式、函数组件 + hooks、CSS Modules、暗/浅双主题令牌；UI 简洁明快，一层展示不嵌套点击。
- 完成后必须真实运行测试与类型检查并把原始输出贴到最后报告里；不要写“应该通过”。

## 要做的
1. 新增 `frontend/src/services/readingStatsApi.ts`
   - 类型 `ReadingStats`、`ReadingHeartbeatPayload`；
   - `sendReadingHeartbeat(materialId, seconds, mode)`；`fetchReadingStats(days = 30)`；
   - 用 `import { apiFetch } from './api'`（先看一下同目录 `readerStateApi.ts` 的写法，保持一致）。
2. 阅读心跳：新增 `frontend/src/features/materials/useReadingHeartbeat.ts`
   - 入参 `(materialId: number | null | undefined, mode: 'text'|'pdf'|'epub', active: boolean)`；
   - `active` 为 false 或 `document.visibilityState !== 'visible'` 时不累计；每 30 秒把刚过去的活跃秒数（四舍五入为 1..30 的整数）上报一次；切到后台/unmount 时把尚未上报的活跃秒数（≥1 秒）尽力上报一次（用 keepalive 或普通 fetch 均可，失败静默不打断阅读，console.debug 即可）；切回前台重新开始计时；`materialId` 变化时重置。
   - 在 `frontend/src/features/materials/MaterialReader.tsx` 里调用它：只要当前资料处于阅读态（非提取中/空资料）就 `active=true`，`mode` 按现有阅读形态映射（文本 → `text`，有 PDF 页码/画布 → `pdf`，EPUB 阅读器 → `epub`；先读代码里现成的模式状态，不要猜）。不要改变任何已有的阅读进度保存逻辑。
3. 统计卡：新增 `frontend/src/features/progress/ReadingStatsCard.tsx` + `ReadingStatsCard.module.css`
   - 拉取 `fetchReadingStats(30)`，加载中显示占位、失败静默降级为不渲染/简短提示，不要卡页面；
   - 展示：今日阅读（如 `12 分钟`，不足 1 分钟显示 `X 秒`）、近 30 天累计、连续天数、高峰时段（`peak_hour` 为空时显示 `—`）、`hourly[24]` 的轻量柱状图（纯 div 高度条，标注 0/6/12/18 或省略；柱色用现有设计令牌，浅色深色都要可读）；
   - 在 `frontend/src/features/progress/ProgressPage.tsx` 里挂到合适位置（卡片式，一眼可见，不加折叠/二级入口）。
4. 测试（vitest + @testing-library，参考同目录现有 `.test.tsx` 写法）：
   - 新增 `frontend/src/features/materials/useReadingHeartbeat.test.tsx`（用 fake timers + mock `readingStatsApi`）：30 秒上报、后台不计时、unmount 补报、失败静默不抛；
   - 新增 `frontend/src/features/progress/ReadingStatsCard.test.tsx`：正常数据渲染出分钟数/连续天数/柱数 24，空数据/接口失败不崩；
   - 若 `ProgressPage` 有既有测试（`frontend/src/features/progress/` 下找一下，有则必须保持通过；若测试因新卡片需要 mock 接口，按现有模式补上）。

## 验收命令（都要真实执行）
```bash
cd /root/Maieutor/frontend
npx vitest run src/features/materials/useReadingHeartbeat.test.tsx src/features/progress/ReadingStatsCard.test.tsx src/features/materials/MaterialReader.test.tsx src/features/progress
npx tsc --noEmit
```
如果 `MaterialReader.test.tsx` 因为新 hook 发请求而失败，优先在测试里 mock 掉 `readingStatsApi`，不要绕过 hook。

## 报告格式（最后必须输出）
1. 改动文件清单（逐文件一句话）
2. 上面两条命令的原始输出（贴关键尾部，含 passed/failed 数）
3. 未完成 / 有疑虑的地方
