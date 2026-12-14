# 任务 WRAP-D1：lesson_wrapups 表与模型（只写代码，不建库）

## 背景（已核实，别重复调研）

落地计划：`docs/plans/2026-12-14-socratopia-wrapup-plan.md`（先读 Task 1 一节）。这是「结课三件套」的第一步：把结课产物（第一人称自传、同伴群聊、下回续接点）持久化。

已核实的事实：
- `backend/app/database.py:61` 有 `Base = declarative_base()`。
- 时间戳统一用 `app.utils.utc.utc_now_db`（`backend/app/utils/utc.py:35`）。
- 现有模型风格参考：`backend/app/models/insight.py`（36 行，短小，Mapped + mapped_column）。
- 迁移目录 `backend/alembic/versions/`，当前最新是 `20261219_104_insight_crop.py`，你的新迁移文件命名必须排在它之后（如 `20261220_105_lesson_wrapup.py`）。

## 要做的事（两件，别扩大）

### 1) `backend/app/models/lesson_wrapup.py`

按下面内容实现（可微调风格，字段语义不许改）：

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
    degraded: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_db)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now_db, onupdate=utc_now_db)
```

注意：外键表名必须先核实（`users` / `materials` / `chapters` 的真实 `__tablename__`，用 grep 确认，别照抄我说的）。`Boolean` 记得 import。

### 2) Alembic 迁移

**不许连数据库跑 autogenerate / upgrade**（本机 DB 在容器里，docker 禁用）。手写迁移：

- `revision` 用 `20261220_105`，`down_revision` 用现有 head（先 `grep -l "down_revision" backend/alembic/versions/*.py` 或读 `20261219_104_insight_crop.py` 的 revision 值确认，**head 必须唯一**，若发现多个 head 就停下来在报告里说明）。
- `upgrade()`：`op.create_table("lesson_wrapups", ...)` + 三个索引（user_id / material_id / chapter_id）+ 唯一约束 `uq_lesson_wrapup_user_chapter`。
- `downgrade()`：`op.drop_table("lesson_wrapups")`。
- 迁移必须能离线校验：`cd backend && /root/.venvs/maieutor-m1/bin/python -c "import alembic.config, alembic.script; ..."` 或直接 `alembic history` 有你的 revision 且链完整（`alembic heads` 只有一个）。**不要 upgrade**。

## 约束

- 只改/新增：`backend/app/models/lesson_wrapup.py`、`backend/app/models/__init__.py`（如该文件有集中导出就加一行）、`backend/alembic/versions/20261220_105_lesson_wrapup.py`。
- **禁 docker**、**禁 git commit/push/reset**、禁改 `backend/app/routers/**`、禁改前端、禁跑 `alembic upgrade`。
- 不要顺手重构别的模型。

## 验收（报告里贴真实输出）

1. `/root/.venvs/maieutor-m1/bin/python -c "from app.models.lesson_wrapup import LessonWrapup; print(LessonWrapup.__tablename__, [c.name for c in LessonWrapup.__table__.columns])"`（在 `backend/` 目录下跑）→ 打印表名与字段。
2. `cd backend && /root/.venvs/maieutor-m1/bin/python -m alembic heads` → 只输出你的 `20261220_105`（或说明为什么是别的）。
3. `cd backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/ -q -x -k "not e2e"` 不得比改动前多红（先跑一次记基线，报告写清基线数字与改动后数字）。

## 报告格式

第一段写「我核实到的真实表名 / head revision」；第二段列改动文件；第三段贴上面三条命令的真实输出；第四段写你偏离本说明的地方（没有就写「无」）。
