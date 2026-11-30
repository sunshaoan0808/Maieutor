"""Bounded shutdown for worker-owned asyncio tasks (not a force-kill)."""
from __future__ import annotations

import asyncio
from collections.abc import Iterable


async def stop_worker_tasks(
    tasks: Iterable[asyncio.Task | None],
    *,
    grace_seconds: float = 5.0,
    cancel_seconds: float = 2.0,
) -> None:
    """Join, cancel on timeout, then join cancellation cleanup.

    A cancellation-resistant coroutine cannot be killed by asyncio. Raise rather
    than report successful shutdown; owners must retain its reference and callers
    must not interpret this failure as permission to close shared DB resources.
    """
    owned = {task for task in tasks if task is not None}
    if asyncio.current_task() in owned:
        raise RuntimeError("A worker cannot join itself")
    if not owned:
        return
    try:
        _, pending = await asyncio.wait(owned, timeout=max(0.0, grace_seconds))
        for task in pending:
            task.cancel()
        if pending:
            _, pending = await asyncio.wait(pending, timeout=max(0.0, cancel_seconds))
        # Retrieve exceptions from all completed children, including failed tasks.
        await asyncio.gather(*(task for task in owned if task.done()), return_exceptions=True)
        if pending:
            raise TimeoutError("Worker tasks resisted cancellation; shutdown incomplete")
    except asyncio.CancelledError:
        # Do not silently abandon children when shutdown itself is cancelled.
        for task in owned:
            if not task.done():
                task.cancel()
        await asyncio.wait(owned, timeout=max(0.0, cancel_seconds))
        raise
