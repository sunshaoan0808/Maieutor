# w-2 前端：账号设置里增加「导出知识 Wiki」入口

仓库：`/root/Maieutor`。先读 `frontend/src/features/settings/sections/AccountSection.studyVault.test.tsx`、`AccountSection.tsx`、`frontend/src/services/accountApi.ts` 再动手。

## 只改这些文件

- `frontend/src/features/settings/sections/AccountSection.tsx`
- `frontend/src/services/accountApi.ts`
- `frontend/src/i18n/en-US.json`
- 新增 `frontend/src/features/settings/sections/AccountSection.knowledgeWiki.test.tsx`

其他文件一律不动。禁止 git 命令、docker 命令、生产数据库操作；禁止打印 token/密码；只改本目录。

## 功能契约

后端 `POST /api/account/export` 已支持 `{"kind":"knowledge_wiki"}`，下载接口已识别 ZIP 类型并返回 `maieutor-knowledge-wiki-...zip` 文件名。前端只补入口，完全照「导出学习数据包」现有模式做：

1. `accountApi` 新增 `startKnowledgeWikiExport: () => apiFetch<AccountExportJob>('/api/account/export', { method: 'POST', body: JSON.stringify({ kind: 'knowledge_wiki' }) })`。
2. `AccountSection.tsx` 在「导出学习数据包」行下面新增一行：
   - label：`导出知识 Wiki`
   - hint：`导出 Obsidian / Markdown Wiki 可直接导入的 ZIP：资料、章节、笔记、错题总索引与双链。`
   - 按钮文案：`导出知识 Wiki`；打包中：`正在打包知识 Wiki…`；失败重试：`重试`
   - 成功后下载按钮：`下载知识 Wiki（{0}）`（含大小或 ZIP），下载 prefix 用 `maieutor-knowledge-wiki`
   - toast 成功：`正在打包知识 Wiki…完成后会通知你。`；失败：`无法开始知识 Wiki 导出`
   - 失败提示行 label `知识 Wiki 状态`，内容 `上次知识 Wiki 导出失败`
   - 本地 state `knowledgeWikiBusy`、`knowledgeWikiJobId`，从 `exports.data` 按 id 找任务，active 判断同 study vault。
3. `en-US.json` 为所有新增中文 key 添加英文翻译（保持现有 JSON 风格/排序）。
4. 新增测试 `AccountSection.knowledgeWiki.test.tsx`：mock fetch，点击按钮后断言 POST `/api/account/export` 的 body 是 `{ kind: 'knowledge_wiki' }`；同时保留现有 `AccountSection.studyVault.test.tsx` 不改。
5. 视觉/交互不要引入多层弹窗；样式复用现有 `Row`/`Button`。

## 验收（必须真实执行并贴最后输出）

在 `/root/Maieutor/frontend` 跑：

- `npx vitest run src/features/settings/sections/AccountSection.studyVault.test.tsx src/features/settings/sections/AccountSection.knowledgeWiki.test.tsx`
- `npx tsc --noEmit`
- `npx eslint src/features/settings/sections/AccountSection.tsx src/services/accountApi.ts src/features/settings/sections/AccountSection.knowledgeWiki.test.tsx`

最后报告：修改文件清单、三项命令退出码/通过数、未完成项（如有）。
