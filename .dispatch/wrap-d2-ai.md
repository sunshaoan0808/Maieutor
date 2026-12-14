# 任务 WRAP-D2：结课产物生成器（结构化 + 反编造校验）

## 背景（已核实，别重复调研）

落地计划：`docs/plans/2026-12-14-socratopia-wrapup-plan.md`（读 Task 2）。这是「结课三件套」的生成层：一次模型调用产出三样东西——第一人称错因自传（diary）、两个同伴课后聊这个学生的 5–7 条（group）、下回续接点（next_hook）。

模板与事实（都已在仓库里，先读，再照抄风格）：
- **`backend/app/services/chapter_quiz_ai.py`（103 行）就是本任务的标准模板**：pydantic 校验模型 + `parse_json()`（剥 ```json 围栏）+ `wrap_untrusted_context(...)` 包住不可信内容。直接 `from app.services.chapter_quiz_ai import parse_json` 复用，**不要复制实现**。
- 不可信内容包裹：`app.utils.prompt_safety.wrap_untrusted_context(label, text, source=..., max_chars=...)`。
- provider 调用方式照 `chapter_quiz_ai.generate_quiz(provider, source, language)` 的写法（它接收 provider 对象自己发请求）。
- 多语言：`from app.i18n import language_instruction, user_locale`（见 `chapter_quiz_service.py` 顶部）。

## 要做的事

### 1) `backend/app/services/lesson_wrapup_ai.py`

pydantic 模型：

```python
class GroupLine(BaseModel):
    speaker: str = Field(min_length=1, max_length=24)   # 必须是 roster 里的名字
    text: str = Field(min_length=8, max_length=200)

class WrapupPayload(BaseModel):
    diary_md: str = Field(min_length=120, max_length=1200)
    group: list[GroupLine] = Field(min_length=5, max_length=7)
    next_hook: str = Field(min_length=4, max_length=40)
```

`validate_payload(payload, roster, evidence_text) -> WrapupPayload`：
- roster 之外的名字 → `ValueError`。
- 只出现 1 个 speaker 的 group → `ValueError`（必须是两个同伴互相接话）。
- group 长度不在 5–7 → pydantic 已挡，重复挡一次也行。
- diary 里出现 `本节课目标` / `学习目标` / `知识点总结` 这类词 → `ValueError`（自传不是教案摘要）。
- **不校验公式是否出现在证据里**（会误杀），但若 `next_hook` 里的关键词在 `evidence_text` 里找不到，记 `logger.warning` 并在返回的 payload 上打 `degraded=True` 属性（用 `model_copy(update=...)` 或返回 tuple，自行选清晰的做法并写 docstring 说明）。

`build_evidence_block(evidence: dict) -> str`：把 `chapter_title / key_points / terms / wrong_questions / highlights / notes / prev_hook` 拼成一段有界的文本（总量 ≤ 6000 字，key_points 前 8 条、terms 前 8 个、错题前 5 道每题截 300 字、划线笔记各前 5 条截 200 字），整体用 `wrap_untrusted_context("Lesson evidence", ..., source=f"chapter:{chapter_id}")` 包住。

`generate_wrapup_payload(provider, evidence: dict, language: str) -> WrapupPayload`：拼 system + user，调 provider，`parse_json`，`WrapupPayload.model_validate`，`validate_payload`。**解析或校验失败一次重试**（同一 provider，再发一次，temperature 略降或附加「严格按 schema 输出 JSON」提示）；两次都失败 → 抛 `ValueError("wrapup_parse_failed")`，**不许编造兜底内容**。

### 2) prompt 三条硬约束（写死在 system 里，中文为主、按 `language` 出对应语言）

1. diary：**第一人称**，写**认知转折**——「我原来以为 X，其实是 Y」，允许写"我卡住了/我说不出来"；禁止知识点清单、禁止"通过本节课我学到了"这类教案腔。
2. group：两个同伴（roster 里的名字）**拿这个学生本人当话题**，可以复述他的错题/错因、可以互相打岔、可以有情绪，但**严禁编造他没做过的动作、不存在的同学、没发生过的对话**。素材只许来自 evidence。
3. next_hook：一句话，**必须指向这节课真实出现过的具体对象**（某个式子/概念名/页码），下一节课开场会接住；不超过 40 字。

### 3) 测试 `backend/tests/test_lesson_wrapup_ai.py`（用假 provider，不发真请求）

- roster 外名字 → ValueError
- 只有一个 speaker → ValueError
- diary 里含「本节课目标」→ ValueError
- `build_evidence_block` 长度 ≤ 6000，且含 `wrap_untrusted_context` 的边界标记
- `parse_json` 能吃 ```json 围栏
- 两次解析失败 → ValueError 且**没有返回编造内容**
- 正常 payload → 通过校验，`group` 5–7 条

## 约束

- 只新增/改：`backend/app/services/lesson_wrapup_ai.py`、`backend/tests/test_lesson_wrapup_ai.py`。
- **禁 docker**、**禁 git commit/push/reset**、禁改 routers / models / 前端 / 迁移。
- 不发真实网络请求（测试里 provider 用 stub；`generate_wrapup_payload` 允许 provider 为任意有 `.chat` 的对象）。
- 不要新引依赖。

## 验收（报告贴真实输出）

1. `cd backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_wrapup_ai.py -v` → 全绿，贴出条数。
2. `/root/.venvs/maieutor-m1/bin/python -c "from app.services.lesson_wrapup_ai import WrapupPayload, build_evidence_block; print('ok')"`（在 backend/ 下）。
3. 回归：`/root/.venvs/maieutor-m1/bin/python -m pytest tests/ -q -k "wrapup or quiz"` 不得比基线多红（先跑一次记基线）。

## 报告格式

第一段：你实际复用了哪些现有函数（文件:行）。第二段：改动文件清单。第三段：验收命令真实输出。第四段：偏离说明（没有就写「无」）。
