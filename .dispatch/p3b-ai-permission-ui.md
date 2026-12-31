# 任务书 P3-B：AI 权限设置面板（前端）

## 目标
在「设置」里加一个 `AI 权限` 分区：用户可以把 AI 写权限切成三档（只读 / 需确认 / 可管理），并能在同一处看到并批准/拒绝 AI 发起的「待确认动作」。

## 仓库与基线（重要）
- 仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`，HEAD `b2b3dc8`。
- **后端 API 由另一个 agent 同步开发**，你不要碰任何后端文件（`backend/` 下一行都别改）。按下面这份**约定契约**写前端即可，联调由主 agent 负责。
- 版本号不要改（`frontend/package.json` 等一律不动）。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker`；禁止读 `.env`。
- 只改本任务列出的文件路径（可新建），不要顺手重构 `SettingsDialog.tsx` 的其它逻辑。
- UI 必须**浅色/深色双主题都正常**：按钮自带底色和字色，不要靠继承页面背景导致白字白底。
- 文案中文，简洁，不要多层嵌套弹窗（用户明确反感点来点去）。

## 后端契约（照此实现，不要自己改名）
- `GET /api/ai/permissions` → `{ "mode": "readonly" | "confirm" | "manage", "updated_at": "ISO 字符串" }`
- `PUT /api/ai/permissions`，body `{ "mode": "readonly" | "confirm" | "manage" }` → 同上（422 = 非法值）
- `GET /api/ai/actions?status=pending&limit=20` → `[{ "id": 1, "tool": "record_practice_result", "summary": "记录本次练习结果：正确 3 / 错误 1", "created_at": "ISO" }]`
- `POST /api/ai/actions/{id}/approve` → `{ "status": "approved", "result": {...} }`；404 不存在/非本人；409 已被处理
- `POST /api/ai/actions/{id}/reject` → `{ "status": "rejected" }`

## 现状勘察（已确认）
- 设置分区是懒加载注册的：`frontend/src/features/settings/SettingsDialog.tsx` 顶部 `lazy(...)` 列表 + 下面 `SECTIONS` 数组（`key/label/icon` 风格）。照 `ToolRouterPanel` 的注册方式加一项。
- 现成范例：`frontend/src/features/settings/sections/ToolRouterPanel.tsx`（用 `useQuery` + `toast` + `Notice` + `Field` + `Group`/`Rows` + `settingsStyles`，样式表 `./modelConnection.module.css`），**照着它的写法和视觉密度做**，别引入新 UI 库。
- API 封装层：`frontend/src/services/aiSettingsApi.ts` + `frontend/src/services/apiClient.ts`（错误提示用 `getApiErrorMessage`）。
- i18n：`tr()` / `trf()` from `../../../i18n`，中文字符串直接写中文即可（照现有文件风格）。
- 测试范例：`frontend/src/features/settings/SettingsDialog.test.tsx`、`frontend/src/features/coach/DeepreadRunButton.test.tsx`（vitest + @testing-library/react，mock 服务层）。

## 要做的事

### 1) `frontend/src/services/aiPermissionApi.ts`（新建）
- `type AiPermissionMode = 'readonly' | 'confirm' | 'manage'`
- `getAiPermission()`、`setAiPermission(mode)`、`listPendingAiActions(limit = 20)`、`approveAiAction(id)`、`rejectAiAction(id)`
- 全部走 `apiClient`（照 `aiSettingsApi.ts` 的 fetch 封装风格，注意 401/422 错误抛出）。

### 2) `frontend/src/features/settings/sections/AiPermissionPanel.tsx`（新建）
- 顶部三档单选卡片（照 `DeepreadRunButton` 里 mode 卡片的交互与可访问性：`role="radio"`/`aria-checked`）：
  - **只读**（默认）：AI 只能看，不能改 → 副标题「AI 只能查询，任何修改都会被拒绝」
  - **需确认**：AI 想改数据时先给你一张待确认卡片 → 「你在下方点批准后才会执行」
  - **可管理**：AI 直接改，留审计日志 → 「适合完全信任时使用」
- 切换立即 `PUT`，成功后 `toast` 提示 + 用返回的 mode 更新本地状态；失败回滚并提示错误。切换中按钮 `disabled` 防连点。
- 下方「待确认动作」列表：`GET` pending；
  - 空态一句话：「暂无待确认动作」
  - 每行显示 `summary`（主文案）+ `tool`（次要小字）+ 两个按钮「批准」「拒绝」；批准后从列表移除并 toast，409 时提示「这条已被处理」并刷新列表。
  - 加载失败显示 `Notice` + 「重试」按钮，不要静默空白。
- 权限模式为 `readonly` 时，列表区仍显示（可以有历史 pending），但加一行说明「当前只读，AI 不会发起新的修改请求」。

### 3) 注册到 `SettingsDialog.tsx`
- 加 `const AiPermissionSection = lazy(() => import('./sections/AiPermissionPanel').then(m => ({ default: m.AiPermissionPanel })))`（如果你的组件导出名是 `AiPermissionPanel`，保持一致）。
- `SECTIONS` 里在 `AI 服务`/`教练` 附近插入一项 `{ key: 'ai-permission', label: 'AI 权限', icon: ShieldCheck }`（图标从 `lucide-react` 取，照现有 import 风格）。
- 不要动既有分区的顺序和 key。

### 4) 测试 `frontend/src/features/settings/sections/AiPermissionPanel.test.tsx`（新建）
mock `services/aiPermissionApi`，至少断言：
1. 首屏渲染三档，当前档位有 `aria-checked="true"`（默认 readonly）。
2. 点「需确认」→ 调用 `setAiPermission('confirm')`，且成功后选中态切换。
3. `listPendingAiActions` 返回 1 条 → 文案渲染出来。
4. 点「批准」→ `approveAiAction(id)` 被调用，行从列表消失。
5. `approveAiAction` 抛 409 错误 → 出现「这条已被处理」提示。
6. `listPendingAiActions` 抛错 → 出现重试按钮，点击后重新请求。
7. 空列表 → 「暂无待确认动作」。

## 交付与自检（必须真的跑）
1. `cd /root/Maieutor/frontend && npx tsc --noEmit -p tsconfig.json` → 必须 exit 0。
2. `cd /root/Maieutor/frontend && npx vitest run src/features/settings/sections/AiPermissionPanel.test.tsx src/features/settings/SettingsDialog.test.tsx` → 全绿。
3. `git status --porcelain` 贴出，确认只动了预期文件、没有改 `package.json`。

## 最终回复格式（中文，简短）
- 新建/修改的文件路径 + 一句话作用
- tsc 与 vitest 的真实输出行（passed 数 + 耗时）
- 已知妥协/未做项（老实写；比如待确认动作在聊天流里还没渲染，明确说明是下一批）
