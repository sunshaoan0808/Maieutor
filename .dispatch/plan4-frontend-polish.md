# 任务：桌面弹窗底部按钮裁切修复 + LessonPage.tsx 复核

工作目录：`/root/Maieutor`（只改 frontend 相关代码与测试）。禁止 git commit/push/reset/checkout/stash/rebase，禁止 docker，禁止读取 `.env*` 或任何密钥文件。禁止运行 `npm run build`（主 agent 稍后统一构建，避免 dist 冲突）；可运行 `npx tsc --noEmit`、`npm run lint`、定向 `npx vitest run`。

## 要做什么
1. 修复**桌面端弹窗底部按钮被裁切**：
   - 先定位真实原因，检查 `frontend/src/ui/overlays.tsx` / `overlays.module.css` 的 `Dialog`、`ConfirmDialog`，以及 `frontend/src/features/challenge/InteractiveChallengeDialog.tsx` 等弹窗底部操作区。
   - 检查在桌面视口较矮（如 1366x768 / 1280x700）、内容较长、按钮换行或底部有两个操作行时，`.dialog` 的 `max-height`、`.dialogBody` 的 `flex/min-height/overflow`、`.dialogFoot` 的 `flex-shrink/安全区/换行/高度` 是否导致 foot 被裁或按钮超出视口。做最小、稳健的 CSS/组件修复，保证弹窗内容可滚动、底部按钮始终可见可点；不要大改视觉风格。
   - 如能加组件/jsdom 测试或 CSS 回归断言更佳；至少提供明确根因与修改理由。
2. **复核 `frontend/src/features/lesson/LessonPage.tsx`**：审阅近期抽卡/挑战/讨论等功能接入后的布局与状态处理，重点检查桌面/移动端溢出、按钮裁切、空状态/加载态/错误态、懒加载边界、交互回调是否遗漏；发现明确缺陷就做小修复并跑定向测试，不确定的只写进报告不要乱改。
3. 验证：运行 `npx tsc --noEmit`、`npm run lint`，以及与改动相关的定向 vitest；报告真实退出码/通过数。

## 交付
简洁中文报告：根因、改动文件、复核发现（已修/未修）、实际验证命令与结果。不要声称全量测试已绿，除非实际跑过。
