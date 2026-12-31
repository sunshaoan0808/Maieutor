# w-1 后端：知识 Wiki 导出 ZIP（Markdown + index + 双链 + 哈希清单）


## 任务边界

- 只改：
  - 新增 `backend/app/services/knowledge_wiki_service.py`
  - `backend/app/services/account_export.py`
  - `backend/app/routers/account.py`
  - 新增 `backend/tests/test_knowledge_wiki.py`
- 仓库内其他文件一律不动（不要改前端、不要改 issues.md、不要改 `.dispatch/`、不要新增迁移）。
- 禁止 git 命令、禁止 docker 命令、禁止运行/删除生产数据库、禁止打印任何 token/密码/连接串；只在本目录工作。

## 数据源（均需按 user_id 隔离）

- `Material`（id、title、file_type、created_at）、`Chapter`（id、material_id、title、order_index、lesson_json）/ `Chapter.lesson_json` 可为空或旧格式（无 mental_model/quick_checks）。
- `Note`（id、title、content、tags JSON、material_id、chapter_id、note_type、updated_at）、`NoteLink`（note_id、link_type、link_id）按 `NoteLink.note_id` 归属。
- `MaterialHighlight`（material_id、chapter_id、quote、note、color、page/locator 可省略）。
- `WrongQuestion` join `Question`（question.content/answer/explanation/chapter_id），过滤 `retracted_at is None`。

## 页面契约

### 文件命名

- 资料：`materials/M{material.id}-{slug}.md`
- 章节：`chapters/C{chapter.id}-{slug}.md`
- 笔记：`notes/N{note.id}-{slug}.md`
- 错题：`review/wrong-questions.md`
- 索引：`index.md`
- 清单：`manifest.json`
- `slug`：NFC 规范化，保留中文/字母/数字/常见连接符，其他字符换成 `-`；折叠连续 `-`；去首尾 `-`；最多 40 字符；空则 `untitled`。文件名唯一由 ID 保证。

### 双链格式

- Obsidian 兼容：`[[C54-标题|标题]]`，目标为文件 stem，不带路径和 `.md`。
- 标题中的 `|`、`[`、`]`、换行需清理或替换，避免破坏 wikilink。

### 内容

- 每个文件 `---` frontmatter：`title`、`type`、`id`（适用时）、`tags` 等，值用 JSON 安全引号。
- `index.md`：
  - `# 知识 Wiki`
  - `## 资料`：资料双链列表
  - `## 章节`：按资料分组/按 `order_index` 列出章节双链
  - `## 笔记`：笔记双链
  - `## 错题`：错题页双链（存在错题时）
- `chapters/C...md`：
  - H1 标题；来源资料双链
  - `## 一句话心智模型`（有 mental_model 时）
  - `## 本课目标`（有 lesson.objective 时）
  - `## 3 个要点`（有 key_points 时）
  - `## 先答后揭晓`：每题 `### 问题`，答案放 `<details><summary>揭晓答案</summary>`（有 quick_checks 时）
  - `## 关键术语`（有 terms 时；含 `page`）
  - `## 小结`（有 summary 时）
  - `## 原文高亮`（该章节或所属资料的高亮）
  - `## 关联笔记`（`Note.chapter_id` 或 `NoteLink` link_type=chapter 指向本章的笔记双链，去重）
  - 没有 lesson_json 也要生成章节页（不要 500）。
- `materials/M...md`：资料元信息；`## 章节` 双链；`## 原文高亮`；`## 关联笔记`（Note.material_id 或 NoteLink material，去重）。
- `notes/N...md`：frontmatter（title/tags/type/created/updated）+ 正文；`## 来源` 列出关联资料/章节双链（note.material_id/chapter_id 以及 NoteLink link_type in material/chapter，指向本用户目标；目标不存在则跳过，不泄露）。
- `review/wrong-questions.md`：每道错题 `## 题目`、题干、`**答案**`、解析、错误次数/掌握状态/错因、`来源：[[C...|...]]`（若章节存在）。没有错题写 `暂无错题`。
- `LessonPack` 用 `app.schemas.lesson.LessonPack.model_validate(chapter.lesson_json)` 读取，校验失败时降级为只渲染章节标题与来源，不允许整包失败。

### manifest.json

```json
{
  "kind": "knowledge_wiki",
  "version": 1,
  "generated_at": "RFC3339",
  "counts": {"materials": 1, "chapters": 1, "notes": 1, "wrong_questions": 0},
  "truncated": [],
  "files": [{"path": "index.md", "sha256": "<64 hex>", "size": 123}]
}
```

- `files` 按 path 排序，覆盖 ZIP 中除 `manifest.json` 外的每一个文件。
- `sha256` 为文件 UTF-8 字节的 SHA-256。
- 当同一用户数据未变时，重新导出的每个 Markdown 文件及 sha256 必须相同（`manifest.generated_at` 可变）。

## 接入现有导出任务

- `account_export.py`：
  - 增加 `write_knowledge_wiki_zip(db, user_id, destination) -> (size, manifest)`（可放在新 service 里再由 account_export import）。
  - 预算同 `ACCOUNT_EXPORT_MAX_BYTES` / `ACCOUNT_EXPORT_MAX_SECONDS`，超限抛 `OwnershipError` 并清理 partial。
  - `run_export_job(kind="knowledge_wiki")` 分支调用新导出器；通知标题用 `知识 Wiki 导出已完成`。
  - `export_archive_kind` 识别 manifest kind=`knowledge_wiki`。
- `routers/account.py`：
  - `CreateExportRequest.kind` 增加 `"knowledge_wiki"`。
  - 下载 filenames 使用 `maieutor-knowledge-wiki-{timestamp}.zip`。
- 仍受账号导出频率限制（24h 3 次、同时 1 个任务）保护。

## 测试（新增 backend/tests/test_knowledge_wiki.py）

用临时 SQLite + `Base.metadata.create_all`，至少覆盖：

1. 基本页面：资料、章节（含 `mental_model` 和 3 条 `quick_checks`）、笔记、错题都生成；`index.md` 含 `[[C...|...]]` 双链；章节页有 `<details>` 与答案。
2. 用户隔离：另一个用户的资料/笔记/错题/高亮不出现。
3. 旧 `lesson_json=None` 章节正常生成，无 500。
4. NoteLink 关联 + 双链去重；目标不存在不报错。
5. `manifest.json` 的 `files` 覆盖所有非 manifest 文件，sha256 与实际字节一致；连续两次导出非 manifest 文件哈希一致。
6. `export_archive_kind` 识别 `knowledge_wiki`；账号导出路由 kind 校验/下载文件名逻辑如可测则测。

运行：
```
cd /root/Maieutor/backend
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_knowledge_wiki.py tests/test_account_export.py -q
```
（如 `test_account_export.py` 不存在则只跑新测试，并在结果里说明。）

## 交付

汇报改动文件、测试命令与真实 passed/failed 数字、任何未完成项。不要提交 git。