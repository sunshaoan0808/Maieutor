# P2：知识 Wiki 导出（Markdown / index.md / [[双链]] / 哈希清单）

日期：2026-12-15
状态：已上线（2026-12-15，commit `7d45f66` / `a046b1b` / `7a76fa8`，已推送并部署）

## 完成情况

- 后端：`knowledge_wiki_service.py`（导出生成）、`knowledge_wiki_vault.py`（`/api/knowledge-wiki/vault-sync` 增量回写，原子写、只统计 stale 不删文件、拒符号链接和越界）、`account_export.py` / `routers/account.py` 复用导出任务，无迁移。
- 前端：`AccountSection.tsx` 新增「导出知识 Wiki」入口，`accountApi.ts` 支持 `maieutor-knowledge-wiki` 下载。
- 测试：`test_knowledge_wiki.py` 11 + `test_knowledge_wiki_vault.py` 8 + `test_knowledge_wiki_hardening.py` 13 = 32 passed；前端 AccountSection 2 passed、tsc=0、eslint=0。
- 线上实测：`kind=knowledge_wiki` 导出 202 → ready、63,221 B、ZIP 72 条目（含 `index.md`、`manifest.json`）；`/api/knowledge-wiki/vault-sync` 已挂载且未认证 401；验收数据已清理。
- 后续：w-5 给 Vault 弹窗补「预览回写 / 回写到 Vault」UI 入口。

## 目标

把用户的学习知识导出为可直接放进 Obsidian / 任意 Markdown Wiki 的 ZIP：

- `index.md`：资料、章节、笔记、错题的总索引，全部用 `[[文件名|标题]]` 双链。
- `materials/M{id}-{slug}.md`：资料页，列出章节双链、资料高亮、关联笔记。
- `chapters/C{id}-{slug}.md`：章节/课时页，含来源资料双链、`mental_model`、`objective`、3 个 `key_points`、`quick_checks` 先答后揭晓、术语、小结、高亮、关联笔记；无课时包的章节也生成基础页。
- `notes/N{id}-{slug}.md`：笔记 Markdown 正文 + frontmatter + 来源/关联对象双链。
- `review/wrong-questions.md`：错题清单（题干、正确答案、解析、错误次数、掌握状态、错因、来源章节双链）。
- `manifest.json`：`kind="knowledge_wiki"`、版本、计数、每个文件的 `path`/`sha256`/`size`（UTF-8 内容哈希，供增量同步/校验）。

## 约束

- 只导出当前用户数据；每条查询都必须带 `user_id` 过滤，不能泄露他人资料。
- 不复制全文资料正文和章节超长原文，只导出知识结构、笔记正文、高亮、错题，避免 ZIP 爆炸。
- 不引入外部依赖；复用现有 `account_export` 预算/所有权检查和 ZIP 导出任务机制。
- Markdown 必须确定性：同一数据渲染两次字节一致（`manifest.generated_at` 除外）；不写当前时间进 Markdown 页面。
- 文件名安全：去路径分隔/控制符、限长、重名以 ID 天然区分；不得出现 `..` 或绝对路径。
- 不新增数据库迁移；不修改前端；不删除任何数据。
