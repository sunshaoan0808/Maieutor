# 任务：今日页顶部只保留一个主行动 CTA（前端）

仓库：`/root/dispatch/wt-20261222-s5a-today-single-action`（Maieutor：React + TypeScript + Vite 前端）。你**只改前端**，不碰 `backend/`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止任何 `docker` 命令；禁止读取 `.env`、`.env.bak*` 或任何密钥文件。
- 只改「允许改的文件」，其余一律不动（包括 `issues.md`、`docs/`）。
- 不新增第三方依赖；注释与用户可见文案用中文。
- 只用 `--mx-*` 设计 token；`npm run css:audit` 必须通过；浅色/深色主题都可读；390px 宽不许横向溢出。

## 已核实的问题
- `frontend/src/features/today/TodayPage.tsx` 顶部先渲染 `CourseCard`（带主 CTA「继续学 / 开始学习 / 去复习…」），紧接着又渲染一张独立的服务端「今日主行动」`primaryAction` 卡片（第二颗主 CTA）。
- 两支 CTA 同时出现、指向同类下一步，违反「今日页顶部只有一个 next action，其他模块降到次要」的产品口径，也造成首屏重复卡片。
- `CourseCard`（`src/features/courses/CourseCard.tsx`）已有课程进度、章节与下一步信息，但 CTA 文案/跳转目前由自身 `nextAction` + `onContinue` 决定。
- 服务端 `getTodayPrimaryAction()` 返回 `TodayPrimaryActionResponse`，`primary_action` 含 `title / handoff / cta / route / badge / estimated_minutes`。

## 允许改的文件
- `frontend/src/features/today/TodayPage.tsx`
- `frontend/src/features/today/today.module.css`（仅追加/小改样式）
- `frontend/src/features/today/TodayPage.test.tsx`（更新/新增测试）
- `frontend/src/features/courses/CourseCard.tsx`（仅在需要支持外部主行动文案/目标时做向后兼容的最小扩展）
- `frontend/src/features/courses/CourseCard.test.tsx`（如存在，仅补测试）

## 要做的
1. **顶部只保留一张主行动卡**：当服务端 `primary_action` 可用时，它是唯一主 CTA：
   - 若同时存在 `primaryCourse`：在顶部同一张卡里保留课程标题/进度/章节上下文 + 展示 `primary_action.title`、`handoff`、`badge`、`estimated_minutes`，按钮文案用 `primary_action.cta`，点击 `navigate(primary_action.route)`；只出现这一颗主 CTA。
   - 若没有 `primaryCourse`：直接渲染服务端主行动卡（从当前独立卡演进/复用样式），不要报错或空白。
   - 删除原独立的第二张「今日主行动」卡片，不再双卡/双 CTA。
2. **降级不能回退**：`secondaryReady=false`、`primary_action` 尚未加载/加载失败/为空、或没有课程时，保留原有可用路径（`CourseCard` + 本地 `nextAction`，或「没有课程 → 去资料库建第一门课」），并且仍然最多一颗主 CTA。不要一直骨架屏。
3. **信息层级清楚**：`NoteMorningProbeCard`、`今日其他`（details 折叠区）保持原位置与行为；不要把任务/热力图等重新搬回首屏。不要动 `today_primary_action` 后端契约。
4. **测试**（`TodayPage.test.tsx` 按现有 mock 风格补/改）：
   - 有 course + 有 `primary_action` 时：只渲染一颗主行动 CTA，按钮文案/跳转取服务端值，且不再出现独立的「今日主行动」标题卡（可按 role/heading 计数断言）。
   - 有 course + 无 `primary_action` 时：回退到课程卡 CTA，不白屏。
   - 无 course + 有 `primary_action` 时：仍能显示服务端主行动 CTA。
   - 移动端不溢出由 CSS 保证（可用现有断点，不新增全局样式）。

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/dispatch/wt-20261222-s5a-today-single-action/frontend && npx tsc --noEmit && npm run lint && npx vitest run src/features/today/TodayPage.test.tsx src/features/courses/CourseCard.test.tsx --reporter=dot
cd /root/dispatch/wt-20261222-s5a-today-single-action/frontend && npm run css:audit
```
若某条命令因环境跑不起来，贴真实报错，不要伪造通过。

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. 测试真实输出（通过数 / 错误数 / 耗时）
3. 未完成 / 有疑虑的地方（没有就写「无」）
