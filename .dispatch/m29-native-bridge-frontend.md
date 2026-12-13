# 任务：M29 端侧登录交接落点页 + 原生桥契约 + 朗读 + 学习数据包导出（前端切片）

仓库：`/root/Maieutor`，你**只改 `frontend/`**，不碰 `backend/`、不碰 `/root/maieutor-thin`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker`；禁止读 `.env*`、密钥文件。
- 只改「允许的文件」，其余不动（含 `issues.md`、版本号、`package.json`）。
- 不新增第三方依赖。注释中文，风格与现有代码一致（`ui/` 组件、`tr()` i18n、CSS module）。
- **所有新 UI 文案都要走 `tr('中文')`**，并在 `src/i18n/*.json` 的现有 key 集合里补三条语言的 key（找不到就按现有 i18n 机制补，别硬编码中文到英文包）。
- 后端由另一个 agent 并行实现，**严格按下面契约**，不要自己改后端、不要等它。

## 允许改的文件
- `frontend/src/services/desktopLoginApi.ts`（新增）
- `frontend/src/lib/nativeBridge.ts`（新增）
- `frontend/src/features/auth/DesktopHandoffPage.tsx`（新增）
- `frontend/src/features/auth/LoginPage.tsx`
- `frontend/src/App.tsx`（只加一条公开路由 `/auth/desktop`）
- `frontend/src/features/materials/useSpeech.ts`（新增）
- `frontend/src/features/materials/MaterialReader.tsx`
- `frontend/src/features/materials/PdfCanvasViewer.tsx`
- `frontend/src/features/settings/sections/AccountSection.tsx`
- `frontend/src/services/accountApi.ts`
- 对应测试：`DesktopHandoffPage.test.tsx`、`useSpeech.test.ts`、`AccountSection.studyVault.test.tsx`（新增），必要时改 `LoginPage.test.tsx`
- i18n 资源文件（`frontend/src/i18n/` 下的 json/ts）

## 后端契约（已定，别改）
- `POST /api/auth/desktop/code`（带 cookie 登录态），body `{"device_id": string|null}` → `{"code": string, "expires_in": 60, "deep_link": "maieutor-thin://signin?code=<code>"}`
- `POST /api/auth/desktop/exchange`（公开）由**原生壳**调用，前端不调。
- `POST /api/account/export` 新增可选 body `{"kind": "account"|"study_vault"}`，返回 `AccountExportJob` 同形状。

## 要做的 4 件事

### 1. `nativeBridge.ts`（契约唯一入口）
- `export const NATIVE_BRIDGE_NAME = 'MaieutorNative'`
- `export function hasNativeBridge(): boolean` — 判定 `typeof window !== 'undefined' && !!window.MaieutorNative?.postMessage`
- `export function isNativeShell(): boolean` — 优先 `hasNativeBridge()`；否则 `/\bMaieutorThin\b/.test(navigator.userAgent)`
- `export function postNative(type: string, data?: unknown): boolean` — 组 `{type, ver: 1, reqId}` 后 `JSON.stringify` 调 `postMessage`；无桥时返回 `false` 且**不抛错**（Web 端行为必须完全不变）
- `export function onNative(handler: (msg: {type: string; data?: unknown}) => void): () => void` — 监听 `window` 的 `maieutor:native` CustomEvent，返回解绑函数
- `declare global { interface Window { MaieutorNative?: { postMessage(json: string): void } } }`
- 约束：绝不 `addJavascriptInterface` 之外的注入；消息 `type` 只接受字符串且长度 ≤ 64，否则丢弃。

### 2. `/auth/desktop` 落点页 + 登录成功交接
- 新页面 `DesktopHandoffPage`：读 `code` 查询参数（缺失则显示「链接已失效」）；
  - 显示「回到 App」主按钮 → `window.location.href = 'maieutor-thin://signin?code=' + encodeURIComponent(code)`
  - `auto=1` 时挂载后 **600ms** 自动尝试一次深链（仅一次，别循环），失败保留按钮
  - 次要操作「复制登录码」用 `navigator.clipboard.writeText`，失败降级 `toast`
  - 页面在 `App.tsx` 里注册为**公开路由**（不在 `AuthGate` 内），带 `usePageChrome`/页面标题保持一致风格
- `LoginPage.tsx`：`await login(...)` 成功后，若 `isNativeShell()` 则
  `const {code} = await requestDesktopCode()` → `navigate('/auth/desktop?code=' + encodeURIComponent(code) + '&auto=1', {replace: true})`；
  拿码失败**不要**挡住登录（catch 后静默继续原流程）。注册成功分支同样处理。
- `desktopLoginApi.ts`：`requestDesktopCode(deviceId?: string)` → 调 `POST /api/auth/desktop/code`，`apiFetch` 带 cookie，返回类型显式声明。

### 3. 朗读（`speechSynthesis`，零依赖）
- `useSpeech.ts`：封装 `supported / speaking / speak(text) / stop()`；`speak` 前 `cancel()`，按语言选 voice（`zh-*` 优先），`rate=1`、`pitch=1`；组件卸载自动 `stop()`；`speechSynthesis` 不存在时 `supported=false` 且按钮不渲染。
- `MaterialReader`（文本模式）工具栏加「朗读 / 停止」按钮：朗读当前章节可见文本（取渲染容器 `innerText`，截断 8000 字符）。
- `PdfCanvasViewer` 工具栏加同样按钮：朗读**当前页**文本（复用页内检索已经缓存的页文本逻辑，抽成可取当前页文本的函数，别重复实现 pdf 解析）。
- 交互：朗读中按钮显示「停止」；切页/切材料/切视图时自动停止。

### 4. 学习数据包导出
- `accountApi.ts`：`startExport()` 保持原签名（默认 `kind=account`），新增 `startStudyVaultExport()` → `POST /api/account/export` body `{"kind":"study_vault"}`。
- `AccountSection.tsx`：在现有「导出账号数据」旁边加「导出学习数据包」按钮，走同样的 job 轮询 + `downloadExport`，按钮禁用/loading 状态与现有按钮一致。
- 下载文件名区分：`maieutor-study-vault-<YYYYMMDD>.zip`（`downloadExport` 加可选 `filenamePrefix` 参数，默认走老逻辑）。

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/Maieutor/frontend && npx tsc --noEmit -p tsconfig.json \
 && npx eslint src/lib/nativeBridge.ts src/features/auth src/features/materials/useSpeech.ts src/features/materials/MaterialReader.tsx src/features/materials/PdfCanvasViewer.tsx src/features/settings/sections/AccountSection.tsx src/services/desktopLoginApi.ts src/services/accountApi.ts --max-warnings 0 \
 && npx vitest run src/features/auth src/features/settings/sections/AccountSection.test.tsx src/features/settings/sections/AccountSection.studyVault.test.tsx src/features/materials/useSpeech.test.ts
```
新测试必须覆盖：
1. 无桥（jsdom 无 `window.MaieutorNative`）时 `postNative` 返回 `false` 且不抛错、`isNativeShell()` 为 false；
2. 有桥时 `postMessage` 收到 `{"type","ver":1,"reqId"}` 形状的 JSON 字符串；
3. `DesktopHandoffPage` 缺 code 显示失效态；有 code 时按钮 href 为 `maieutor-thin://signin?code=...`；
4. `useSpeech`：`speechSynthesis` 缺失时 `supported=false`；存在时 `speak()` 调 `cancel` + `SpeechSynthesisUtterance` 且 `stop()` 生效；
5. `AccountSection` 点「导出学习数据包」发出 `kind:"study_vault"` 的 POST。

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. 测试真实输出（通过数 / 失败数 / 耗时）
3. 未完成 / 有疑虑的地方（没有就写「无」）
