"""单一调度领导者选举。

FastAPI lifespan 会在进程内启动十余个周期循环（导出文件保留、删除重试、
投影 outbox、教练闲置摘要、draw/H5P 预生成、上传图片 GC、笔记诊断、
agent runtime、知识抽取/投影 worker 等）。同一个数据库上运行多个 API
进程（uvicorn --workers N、compose 多副本）时，这些循环原本会在每个进程里
各启动一份，造成重复调度。

在 PostgreSQL 上，我们用一个独立的 NullPool 连接持有会话级 advisory lock：
必须避开 SQLAlchemy 连接池，否则“关闭”连接只是把物理连接还回池子，锁不会
释放。只有持锁的进程启动这些循环；连接断开（包括进程崩溃）时 PostgreSQL
自动释放锁，其余进程重启后即可接管。SQLite（桌面端单进程）没有 advisory
lock，也不存在多进程部署，因此直接视作唯一进程。

需要恢复旧行为（每个进程都启动循环）时，设置
SCHEDULER_LEADER_ELECTION=false。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings

logger = logging.getLogger(__name__)

# 固定的 32 位锁键（ASCII "MAE5"），跨进程必须保持一致。
SCHEDULER_LEADER_LOCK_KEY = 0x4D414535


@dataclass
class SchedulerLeaderLock:
    """持有 advisory lock 的专用连接（以及我们创建的专用引擎）。"""

    connection: Any
    engine: Any = None


async def acquire_scheduler_leader(
    engine: Any = None, *, key: int = SCHEDULER_LEADER_LOCK_KEY
) -> tuple[bool, SchedulerLeaderLock | None]:
    """尝试取得调度主锁，返回 (是否领导者, 锁句柄)。

    非领导者返回 (False, None)。锁句柄必须保持存活直到进程退出，释放即
    关闭连接。数据库异常时按“领导者”处理（fail-open），避免锁机制本身把
    后台调度全部静默停掉。
    """
    if not settings.SCHEDULER_LEADER_ELECTION:
        return True, None

    own_engine = False
    if engine is None:
        if not settings.DATABASE_URL.startswith("postgresql"):
            # SQLite 桌面端：单进程运行，无需互斥。
            return True, None
        engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
        own_engine = True

    dialect = getattr(getattr(engine, "dialect", None), "name", "")
    if dialect != "postgresql":
        if own_engine:
            await engine.dispose()
        return True, None

    conn = None
    try:
        conn = await engine.connect()
        acquired = bool(
            await conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})
        )
        if not acquired:
            await conn.close()
            if own_engine:
                await engine.dispose()
            return False, None
        return True, SchedulerLeaderLock(connection=conn, engine=engine if own_engine else None)
    except Exception as exc:  # noqa: BLE001 - 锁失败不能阻断启动
        logger.warning(
            "调度领导者锁获取失败，按领导者继续启动（可能重复调度）: %s", type(exc).__name__
        )
        if conn is not None:
            try:
                await conn.close()
            except Exception:  # noqa: BLE001
                pass
        if own_engine:
            try:
                await engine.dispose()
            except Exception:  # noqa: BLE001
                pass
        return True, None


async def release_scheduler_leader(lock: SchedulerLeaderLock | None) -> None:
    """关闭持有锁的连接（PostgreSQL 随之释放 advisory lock）。

    优先 invalidate()：绕过连接池把物理连接真正关掉，否则会话级 advisory
    lock 会跟着还回池子的连接继续存在。
    """
    if lock is None:
        return
    conn = lock.connection
    try:
        invalidate = getattr(conn, "invalidate", None)
        if invalidate is not None:
            await invalidate()
        else:
            await conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("释放调度领导者锁失败: %s", type(exc).__name__)
    if lock.engine is not None:
        try:
            await lock.engine.dispose()
        except Exception as exc:  # noqa: BLE001
            logger.warning("释放调度领导者引擎失败: %s", type(exc).__name__)
