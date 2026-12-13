# 任务：聊天流内联「待确认动作」卡片（P3 妥协项收尾）

## 背景
AI 写权限三级已上线（2.10.0，提交 56cd53e）。`confirm` 模式下写工具会落 `ai_pending_actions` 表，
目前用户只能去「设置 → AI 权限」里批准/拒绝；聊天流里完全看不出 AI 想干什么。本次要把待确认动作
内联渲染到产生它的那条对话里。

## 铁律（违反即失败）
- 禁止执行 `git commit / push / reset / checkout / stash / rebase / merge`。
- 禁止执行任何 `docker` 命令。
- 禁止读取或修改 `.env`、`backend/.env`。
- 不要改版本号文件（`backend/app/__init__.py` 等 9 处）；不要动 `frontend/dist`。
- 只改本任务书列出的文件；新增文件前先确认没有同名实现。
- 必须真跑测试并贴真实输出，不许「预计通过」。

## 后端（`backend/app/routers/ai_permissions.py`）
1. `_action_out()` 增加两个字段：`conversation_id`、`turn_id`（从 `context_json` 解析，缺失返回 `null`）。
   现有字段保持不变，前端面板不受影响。
2. `GET /api/ai/actions` 增加可选查询参数 `conversation_id: Optional[int]`：
   - 传了就只返回该会话的动作（从 `context_json` 里筛选；先用 `json_extract` 或取回后在 Python 里过滤，
     注意 SQLite/PostgreSQL 兼容，Python 过滤更稳）；
   - 仍保持 `user_id == current_user.id` 的隔离与 `status` 过滤、`limit`。
3. 现有测试文件 `backend/tests/test_ai_permission_gate.py` 里补两条用例：
   - 带 `conversation_id` 时只返回该会话动作；
   - 其他用户的动作不可见（已有则跳过重复）。
   测试用现有的 TestClient/依赖覆盖写法，保持与其他用例一致的风格。

## 前端
- 新增 `frontend/src/features/coach/PendingActionsBanner.tsx`：
  - props：`conversationId: number`；
  - 挂载时 `GET /api/ai/actions?status=pending&conversation_id=<id>`；
  - 有待确认动作时，在消息列表底部渲染紧凑卡片：每条一行「工具摘要 + 批准 / 拒绝」两个按钮；
  - 点批准 → `POST /api/ai/actions/{id}/approve`，成功后从列表移除并提示「已批准执行」；失败展示后端 message；
  - 点拒绝 → `POST /api/ai/actions/{id}/reject`，成功后移除；
  - 无待确认动作时渲染 `null`（不占位、不闪烁）。
  - 全部样式走 `--mx-*` token，按钮自带底色/字色，明暗两套都正常；移动端 412px 宽不溢出。
- 新增 `frontend/src/features/coach/PendingActionsBanner.test.tsx`：至少 5 条断言（有动作渲染、空列表不渲染、
  批准调用正确 URL、拒绝调用正确 URL、加载失败静默不崩）。
- 修改聊天页把 banner 挂上：先读 `frontend/src/features/coach/` 下聊天消息列表组件
  （`ChatView*` / `MessageList*` / `Composer.tsx` 的同级），确认当前会话 id 的来源后，在消息流末尾渲染
  `<PendingActionsBanner conversationId={...} />`。只加这一处，别重构布局。
- 若 `frontend/src/services/aiPermissionApi.ts` 缺按会话查询/批准/拒绝的方法，在那里补，别在组件里裸写 fetch。

## 验收（必须贴真实输出）
1. `cd backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_ai_permission_gate.py` → 全绿，贴 `N passed in Xs`。
2. `cd frontend && npx tsc --noEmit -p tsconfig.json` → exit 0。
3. `cd frontend && npx vitest run src/features/coach/PendingActionsBanner.test.tsx` → 贴 `Tests N passed`。
4. `cd frontend && npx vitest run src/features/settings/sections/AiPermissionPanel.test.tsx` → 回归仍绿。

## 交付说明（写在最后）
- 改了哪些文件、每个文件做了什么；
- 真实测试输出原文；
- 任何妥协（例如找不到会话 id 来源、只能按最近会话兜底）必须明说。
