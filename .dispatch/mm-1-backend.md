# mm-1 后端：课时包心智模型 + 3 条先答后揭晓自测

先读 `/root/Maieutor/docs/plans/2026-12-15-lesson-mental-model.md` 的「数据契约」「后端验收」两节，严格按契约实现，不要自行扩大功能。

## 目标

- `LessonPack` 增加 `mental_model` 与 `quick_checks`（3 条，对齐 key_points）。
- `lesson_pack.py` 生成 prompt 与 Pydantic schema 强制产出这两项。
- 补测试，保证旧 lesson_json 仍可解析、坏模型输出重试一次后失败。

## 文件白名单（只准改这些）

- `backend/app/schemas/lesson.py`
- `backend/app/services/lesson_pack.py`
- `backend/tests/test_lessons_api.py`
- `backend/tests/test_lesson_pack.py`（新增）

**不许动前端、路由、迁移、模型、其他测试；需要改白名单外文件就停下在报告里说明。**

## 必须遵守

- **禁止任何 git 命令；禁止打印任何 token/key/连接串；禁止删库/写库/禁 docker；只改 `/root/Maieutor` 目录。**
- 不改 `lesson_tutor`、讨论课、章末自测、课程生成路由的行为。
- `LessonPack` 新字段用默认值（`Optional[str] = None`、`Field(default_factory=list, max_length=3)`），不要破坏旧数据读取。
- `_GeneratedLesson` 里 `mental_model` 必填、`quick_checks` 恰好 3 条；`_GeneratedQuickCheck` 用 Pydantic 校验 question/answer 非空且有合理长度上限（question <= 500，answer <= 2000）。
- Prompt 严格 JSON 形状要增加：
  - `"mental_model":"..."`：1–2 句说清本课最核心的机制/因果，不是 summary 复述；
  - `"quick_checks":[{"question":"...","answer":"..."},...]`：恰好 3 条、顺序对应 key_points；question 要求解释/预测/应用而非 yes/no；answer 2–3 句且必须有原文依据。
- 不新增依赖，不调用真实外部网络。

## 验收（报告里贴真实命令尾部）

```bash
cd /root/Maieutor/backend
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_pack.py tests/test_lessons_api.py -q
```

`test_lesson_pack.py` 至少覆盖：
- 正常生成：`mental_model` 与 3 条 `quick_checks` 均返回并保留顺序；
- 少一条 / 只有 2 条 quick_checks / 缺 mental_model / 空 answer → 2 次尝试后抛 `ValueError("课时包生成失败")`；
- prompt 包含 `mental_model`、`quick_checks`、`exactly 3`/「恰好 3 条」等契约要求。

`test_lessons_api.py`：
- `LESSON_JSON` fixture 补 `mental_model` 和 3 条 `quick_checks`；
- 生成测试断言返回新字段；
- 增加一条测试：旧格式 lesson_json（无新字段）GET 仍 200 且 `mental_model` 为 null / `quick_checks` 为空数组（或用 schema 直接验证，选简单真实的做法）。

## 报告格式

1. 改动文件与契约实际签名；
2. 真实 pytest 输出尾巴；
3. 偏离本说明处（没有写「无」）与未做/不确定项。
