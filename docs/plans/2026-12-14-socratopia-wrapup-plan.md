# 结课三件套落地计划（Socratopia 对照 → 我们）

> **For Hermes:** 用 subagent-driven-development 逐任务执行；每个 Task 独立 commit。

**Goal:** 把「结课后同伴聊你 + 第一人称错因自传 + 下回续接点」做成我们课时页的真实产物，并顺带补开课空窗期与制卡成本明示。

**Architecture:** 新增 `lesson_wrapups` 表按 `(user_id, chapter_id)` 幂等；`lesson_wrapup_ai.py` 用我们现有的 pydantic + `parse_json` + `wrap_untrusted_context` 模式做一次结构化生成；`POST /api/lessons/chapters/{id}/wrapup` 产、`GET` 取；前端在结课后区域渲染三块，群聊是只读气泡、无输入框。

**Tech Stack:** FastAPI + SQLAlchemy async + Alembic + pydantic；AI 走 `app.ai.factory.AIProviderFactory`（与 `chapter_quiz_service.py` 同款）；前端 React + CSS Modules + vitest。

---

## 0. 研究结论与取舍（决定做什么、不做什么）

竞品实测证据见 `/root/srlab/socratopia/FINDINGS.md`（18 节）。对照我们的真实代码：

| 他们的机制 | 我们的现状（已核代码） | 决策 |
|---|---|---|
| 结课 Diary：第一人称写**认知转折**，不是知识点摘要 | 无结课概念；`backend/app/routers/lessons.py` 只有 `/complete`、`/cards` | **做**（M1-T2） |
| 结课后同伴群聊 5–7 条，**只读、无输入框**，拿学生真实错误当素材 | 课时页无对话层（`LessonPage.tsx` 无 chat），有 `WrongQuestion`、`highlight`、`note` 可当素材 | **做**（M1-T3） |
| 收尾台词指定**下回续接点**（"下回从 g(x) 那行接着问"） | 无 | **做**（M1-T4） |
| 开课等待做「有节奏的空窗」：阶段文案 + 计时 + 一句安抚 | `/generate` 只有 loading | **做**（M2） |
| 结课时让学生选卡片数量并明示成本 | `/cards` 固定 3–5 张，无参数、无成本提示 | **做**（M3） |
| 打字卡顿根因是样式写得太宽导致每键重算几万节点 | 未测过 | **测**（M4，先量再改） |
| 手办/抽签/荣誉等级/证书/宠物 | 无任何对应物 | **不做**（与"学习工具"定位无关，纯增长装置） |
| 学习报告邮件、长期记忆、因材施教笔记 | 有 `learning_event`、`learner_model`，但无邮件基建 | **缓**（单独立项，不在本轮） |

---

## Task 1: 建 `lesson_wrapups` 表与模型

**Objective:** 结课产物可持久化、可幂等重取。

**Files:**
- Create: `backend/app/models/lesson_wrapup.py`
- Create: `backend/alembic/versions/20261220_105_lesson_wrapup.py`（编号取当前 head 之后，执行前先 `alembic heads` 复核）
- Modify: `backend/app/models/__init__.py`（导出）

**Step 1: 写模型**

```python
"""One wrap-up per (user, chapter): diary, companion chatter, next hook."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.utils.utc import utc_now_db


class LessonWrapup(Base):
    __tablename__ = "lesson_wrapups"
    __table_args__ = (
        UniqueConstraint("user_id", "chapter_id", name="uq_lesson_wrapup_user_chapter"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id", ondelete="CASCADE"), index=True)
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), index=True)
    diary_md: Mapped[str] = mapped_column(Text, default="")
    group_lines: Mapped[list] = mapped_column(JSONB, default=list)
    next_hook: Mapped[str] = mapped_column(String(120), default="")
    model: Mapped[str] = mapped_column(String(120), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_db)
```

**Step 2: 迁移**

`alembic revision --autogenerate -m "lesson wrapup"`，人工检查只含 `lesson_wrapups` 建表 + 唯一约束；`alembic upgrade head`。Expected: exit 0；`\d lesson_wrapups` 有 `uq_lesson_wrapup_user_chapter`。

**Step 3: Commit** `feat(wrapup): lesson_wrapups 表`

---

## Task 2: 生成器（结构化 + 反编造校验）

**Objective:** 一次调用产出 diary / group / next_hook，且**只能引用给到的证据**。

**Files:**
- Create: `backend/app/services/lesson_wrapup_ai.py`
- Test: `backend/tests/test_lesson_wrapup_ai.py`

**Step 1: 写失败测试**

```python
from app.services.lesson_wrapup_ai import WrapupPayload, validate_payload

def test_rejects_group_with_two_speakers_only():
    p = WrapupPayload(diary="我" * 200, next_hook="下回从 g(x) 接着问",
                      group=[{"speaker": "灵霓", "text": "a"}, {"speaker": "灵霓", "text": "b"}])
    with pytest.raises(ValueError):
        validate_payload(p, roster=["灵霓", "闻莺"])
```

（另加：diary 少于 120 字拒收；next_hook 超过 40 字拒收；group 少于 5 条或多于 7 条拒收；出现证据里没有的公式 token 时**只记 warning 不拒收**，避免误杀。）

**Step 2: 实现**

- pydantic：`GroupLine{speaker, text(min 8, max 200)}`、`WrapupPayload{diary_md, group(5..7), next_hook(≤40)}`。
- `parse_json` 复用 `chapter_quiz_ai.parse_json`（直接 import，不复制）。
- **prompt 三条硬约束**写在 system 里：
  1. diary 用**第一人称、写认知转折**（我原来以为 X → 其实是 Y），不写知识点清单，不提"本节课目标"。
  2. 群聊里两个同伴**拿这个学生本人当话题**，可以把他的错题复述出来，可以互相打岔，但**不许编造他没做过的动作或班级里不存在的人**。
  3. next_hook 必须指向**这节课里真实出现过的具体对象**（某个式子/概念名），由下一节课的开场接住。
- 证据块用 `wrap_untrusted_context("Lesson evidence", ..., source=f"chapter:{id}")` 包起来，防注入。
- 空证据兜底：若没有任何错题/笔记/划线，只允许生成 diary + next_hook，`group` 允许 3 条（降级，记 `degraded=True`）。

**Step 3: 跑测试** `cd backend && python -m pytest tests/test_lesson_wrapup_ai.py -v` → 全绿。

**Step 4: Commit** `feat(wrapup): 结课产物生成器与反编造校验`

---

## Task 3: 服务层与路由（幂等 + 重生成）

**Objective:** `GET` 取已有，`POST` 生成或强制重生成；不动 `/complete` 的返回结构（降低回归面）。

**Files:**
- Create: `backend/app/services/lesson_wrapup_service.py`
- Modify: `backend/app/routers/lessons.py`（末尾追加两个路由）
- Test: `backend/tests/test_lesson_wrapup_route.py`

**Step 1: 服务签名**

```python
async def get_wrapup(db, user_id: int, chapter_id: int) -> LessonWrapup | None
async def generate_wrapup(db, user_id: int, chapter_id: int, *, force: bool = False) -> LessonWrapup
```

- 证据抽取限长：`key_points` 取前 8 条、`terms` 前 8 个、错题前 5 道（题干截 300 字）、划线/笔记前 5 条（各截 200 字），总量 ≤ 6,000 字。
- `force=False` 且已有记录 → 直接返回；`force=True` → 覆盖写同一行（保 `created_at` 首次值另存 `updated_at`）。
- provider 调用失败**不落空行**，抛 502，前端显示"同伴们没聊起来，点一下重试"。

**Step 2: 路由**

```
GET  /api/lessons/chapters/{chapter_id}/wrapup   -> 200 | 404
POST /api/lessons/chapters/{chapter_id}/wrapup?force=false -> 201
```

两条都走 `_owned_chapter()` 做归属校验（复用已有函数，不新写权限逻辑）。

**Step 3: 测试**（用既有 test fixture 造 user+material+chapter）
- 首次 POST → 201 且库里有 1 行；再 POST → 仍 1 行、`id` 不变（幂等）；`force=true` → 内容变化但 `id` 不变。
- 非本人 chapter → 404。

**Step 4: Commit** `feat(wrapup): 结课产物服务与路由`

---

## Task 4: 前端三块（续接点 / 自传 / 群聊）

**Objective:** 结课后原地出现，群聊**只读、无输入框**。

**Files:**
- Create: `frontend/src/features/lesson/LessonWrapup.tsx`、`LessonWrapup.module.css`、`LessonWrapup.test.tsx`
- Modify: `frontend/src/features/lesson/LessonPage.tsx`（complete 成功后挂载）
- Create: `frontend/src/features/lesson/wrapupApi.ts`

**Step 1: 组件骨架**

- 顶部一行 `next_hook`：样式是**引用块**不是进度条，前缀「下回」。
- 中段 Diary 卡：第一人称正文 + 「改一改」→ 跳 `notes`（写进笔记，不新造编辑器）。
- 下段群聊：两个同伴头像 + 气泡，逐条 220ms 淡入；列表底部一行小字「同伴在聊这节课 · 只读」。**不渲染 textarea/input**（测试断言）。
- 加载态三阶段文案（2s 一换）：「同伴们在翻这节课的记录…」→「在争你那步错在哪…」→「快聊完了…」。

**Step 2: 失败测试先写**

```tsx
it('群聊区没有输入框', async () => {
  render(<LessonWrapup data={fixture} />);
  expect(screen.queryByRole('textbox')).toBeNull();
});
it('续接点渲染在引用块里', () => {
  render(<LessonWrapup data={fixture} />);
  expect(screen.getByText(/下回/)).toBeInTheDocument();
});
```

**Step 3: 跑** `cd frontend && npx vitest run src/features/lesson/LessonWrapup.test.tsx` → 2 passed。

**Step 4: 挂载** LessonPage 结课后区域；`data` 为 null 时静默不渲染（不占位）。

**Step 5: Commit** `feat(wrapup): 课时页结课三件套`

---

## Task 5: 开课空窗期（M2）

**Objective:** `/generate` 等待期从 spinner 换成有节奏的空窗。

**Files:** Modify `frontend/src/features/lesson/LessonPage.tsx`、`lesson.module.css`。

- 阶段文案（3 段，各 ~3s）+ 顶部计时（`mm:ss`）+ 一句安抚「备一节课要一两分钟，先去倒杯水」。
- 计时器 `useEffect` 清理，卸载即停；**不引入新依赖**。
- 验收：CDP 拦截 `/generate` 延迟 8s，截图确认三段文案依次出现且计时在走。

**Commit** `feat(lesson): 开课等待期阶段文案与计时`

---

## Task 6: 制卡数量与成本明示（M3）

**Objective:** `/cards` 支持 `count`，返回 `estimated_credits` 与 `final_count`；前端 −/+ 选择器 + 一行说明。

**Files:** Modify `backend/app/routers/lessons.py`（`create_lesson_cards` 签名与返回）、`backend/app/schemas/*`（若 `LessonCardsResult` 在此）、`frontend/src/features/lesson/LessonPage.tsx`。

- 后端多生成候选后按 `count` 取前 N；`estimated_credits = len(candidates[:count]) * 单卡估算常数`（常数放 `app/services/credit_estimate.py`，注释写明是估算）。
- 文案照抄竞品的**预期管理**句式：「多选会多花一点算力；质量门槛仍然生效，最终可能少于你选的数量。」
- 测试：`count=1` → 1 张；`count=9` → 422（`le=5`）。

**Commit** `feat(lesson): 制卡数量可选并明示成本`

---

## Task 7: 输入性能体检（M4，先量后改）

**Objective:** 用真实数字判断我们有没有「样式太宽导致每键重算」的问题。

**Files:** Create `/root/srlab/perf_input.py`（QA 脚本，**不入仓库**）。

- CDP 打开课时页/QuickChat，`Performance.enable` + `Performance.getMetrics`，在 `input` 事件前后取 `RecalcStyleDuration`/`RecalcStyleCount`，连打 20 个字符取均值。
- 基线判定：**单键 > 16ms 或单键 recalc > 300 个节点** → 视为有问题，再用 DevTools 的 `Elements → Styles` 找宽选择器（重点查 `[class*=]`、`> *`、`* { }`）。
- 结论先写进 `issues.md`（现象/病根/修法），**有数字才改**；没数字就明确写"未复现"。

**Commit**：只在真发现问题时提交修复。

---

## 验收口径（全部要有真实输出）

1. `cd backend && python -m pytest -q` → 全绿（当前 34 passed，新增不少于 6 条）。
2. `cd frontend && npx tsc --noEmit` → 0 error；`npx vitest run` → 全绿（当前 1285 passed / 6 skipped）。
3. `cd frontend && npm run build` → 0 error。
4. 真机/CDP：结课后三块真实渲染，群聊区 `document.querySelectorAll('input,textarea').length === 0`，`next_hook` 文本非空且指向这节课的真实对象。
5. 数据：`lesson_wrapups` 首次 1 行；重复 POST 仍 1 行。

## 明确不做（本轮）

- 手办/抽签/纪念品/荣誉等级/结课证书：与学习效果无关，且要一整套资产与发放逻辑。
- 学习报告邮件、跨课长期记忆、因材施教笔记：需要邮件基建与检索层，单独立项。
- 语音朗读/语音输入：本机无头 Chromium 无语音引擎，验不了就不开工。
