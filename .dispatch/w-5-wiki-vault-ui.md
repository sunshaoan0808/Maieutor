# w-5 前端：Obsidian Vault 回写知识 Wiki

只改本目录（/root/Maieutor），禁止 git 命令，禁止打印/读取凭据，禁止删库、禁止改其他文件。

## 文件范围（只允许改这些）
- `frontend/src/services/obsidianImportApi.ts`
- `frontend/src/features/notes/NotePanels.tsx`
- `frontend/src/i18n/en-US.json`
- 新增 `frontend/src/features/notes/VaultDialog.knowledgeWiki.test.tsx`

## 后端契约（已上线，勿改后端）
`POST /api/knowledge-wiki/vault-sync`
body: `{ "vault_path": string, "subdir": string (可选，默认 "Maieutor-Wiki"), "dry_run": boolean (可选，默认 false) }`
响应（字段以其实际 schema/服务为准，先读 `backend/app/routers/knowledge_wiki_vault.py` 确认）：包含 created/updated/skipped 等计数以及 stale 统计；失败会走 apiFetch 错误处理返回 null。

## 需求
在现有 `VaultDialog`（`NotePanels.tsx` 约 277 行起）里增加「回写知识 Wiki」区块，复用同一个 `path` 输入框和 `manualSupported` 控制：
1. 新状态：`wikiSubdir` 默认 `Maieutor-Wiki`（可选输入，留空则请求默认）、`wikiBusy`、`wikiRes`（预览或回写结果）。
2. 两个按钮：`预览回写`（dry_run=true）和 `回写到 Vault`（dry_run=false），均有 loading、路径为空时 disabled。保留原「开始同步」按钮与所有旧逻辑不动。
3. 回写成功后展示计数摘要（新增/更新/跳过/未关联旧文件 stale 等，以后端返回字段为准），并用 toast 报结果；失败 toast 报错，不要把失败当成功。
4. 新增 API 封装函数（放 `obsidianImportApi.ts` 或独立导出，避免破坏现有导入）及完整 TypeScript 类型，不使用 `any`。所有新增中文文案补进 `en-US.json`（保持现有 key 风格）。
5. 按钮/提示的样式沿用现有组件与主题变量，确保浅色与深色都可读（用户主力是浅色安卓手机）。文案简洁中文。

## 测试与验收（必须真跑）
新增 `VaultDialog.knowledgeWiki.test.tsx`，mock `syncObsidianVault`、`syncEngine.syncAll`、新回写 API 与 toast，至少覆盖：
- 输入路径后点击「预览回写」：调用参数为 `{vault_path, subdir, dry_run:true}`，展示后端摘要。
- 点击「回写到 Vault」：调用 `dry_run:false`，成功后展示摘要并 toast。
- 空路径时按钮 disabled。
运行并贴出结果：
```
cd /root/Maieutor/frontend
npx vitest run src/features/notes/VaultDialog.knowledgeWiki.test.tsx
npx tsc --noEmit
npx eslint src/features/notes/NotePanels.tsx src/features/notes/VaultDialog.knowledgeWiki.test.tsx src/services/obsidianImportApi.ts
```
限时 10 分钟；若某个全量命令慢，先保证测试文件通过并如实报告未跑的项。最后回复：改动文件列表、测试输出摘要、遗留问题。不要自述“应该通过”，必须附命令输出。
