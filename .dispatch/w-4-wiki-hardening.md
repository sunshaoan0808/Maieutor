# w-4 后端加固：知识 Wiki 服务契约审计 + 对抗测试

**工具硬约束：只有 `shell` / `edit` / `write` / `tree` 等工具；禁止调用 `bash`、`read`（会报错）。读文件用 `shell` 执行 `sed -n`/`cat`，改文件用 `write`/`edit`。**

仓库：`/root/Maieutor`。先读 `.dispatch/w-1-wiki-export.md`、`docs/plans/2026-12-15-knowledge-wiki-export.md`、`backend/app/services/knowledge_wiki_service.py`、`backend/tests/test_knowledge_wiki.py` 和 `backend/app/models/{material,note,highlight,question}.py`。

## 只改这些文件

- `backend/app/services/knowledge_wiki_service.py`（仅在测试证明真实缺陷时最小修复）
- 新增 `backend/tests/test_knowledge_wiki_hardening.py`

其他文件一律不动（不改 `routers/account.py`、`account_export.py`、`main.py`、前端、迁移）。禁止 git/docker/生产数据库；禁止打印 token；只改本目录。可使用 `shell`、`write`、`edit` 工具（当前环境 bash 工具不可用，用工具名 `shell`）。

## 硬约束

- **不得修改** `KnowledgeWikiBuilder.__init__/build` 的签名与返回约定（`build() -> tuple[int, dict]`），不得修改 `slugify`/`escape_wikilink_title`/`compute_sha256`/`write_knowledge_wiki_zip` 等公共函数签名；`builder.files` 仍为 `dict[str, bytes]`。
- 不新增依赖、不改表结构；保持现有 `tests/test_knowledge_wiki.py` 全绿。
- 若发现问题，优先用测试锁定，再做最小修复；如果无法在不改签名下修，记录到报告让 controller 处理。

## 新测试（`test_knowledge_wiki_hardening.py`）尽量覆盖

1. **跨用户隔离**：用户 B 的 Material/Chapter/Note/WrongQuestion/MaterialHighlight 不得出现在用户 A 的 ZIP；用户 A 的 NoteLink 指向 B 的对象时不得生成 B 的链接/内容。
2. **无 lesson_json / 损坏 lesson_json**：章节仍生成页面不抛 500，正文有基础标题和来源；不要因 `LessonPack` 校验失败整包失败。
3. **确定性**：同一份 fixture 连续 build 两次，所有 Markdown/非 manifest 文件字节完全一致；manifest 的 `files` 覆盖除 `manifest.json` 外每个文件且 sha256/size 与内容匹配（manifest 自身不列入 `files`）。
4. **文件名安全**：含 `/`、`..`、控制字符、超长/空标题的 Material/Note/Chapter 生成路径不含 `..`、不以 `/` 开头、无控制符，且唯一可区分；slug 空时 `untitled`。
5. **wikilink 转义**：标题含 `|`、`[`、`]`、换行时 `[[...|...]]` 格式仍可解析、不破坏索引/来源链接。
6. **去重**：同一笔记同时通过 `Note.chapter_id` 与 `NoteLink` 关联到同一章节时，章节「关联笔记」只出现一条；同一高亮不重复。
7. **空用户**：无资料/章节/笔记/错题也能生成 `index.md`、`manifest.json` 和空错题页，计数为 0。
8. 你从代码中发现的其它真实边界问题（例如高亮归属、排序、frontmatter 引号/换行注入、ZIP 内路径）。

不要为了凑数写重复现有 `tests/test_knowledge_wiki.py` 已覆盖的浅层断言；每条测试要能独立失败。

## 验收（真实执行并贴最后输出）

```bash
cd /root/Maieutor/backend
/root/.venvs/maeutor-m1/bin/python -m pytest tests/test_knowledge_wiki.py tests/test_knowledge_wiki_hardening.py -q
```

最后报告：新增测试覆盖点、修复的真实缺陷（如有）、pytest 通过数。
