"""Bounded, best-effort cleanup for locally owned streaming resources."""
from __future__ import annotations

import asyncio
import inspect
import logging

logger = logging.getLogger(__name__)
CLEANUP_TIMEOUT_SECONDS = 2.0


def _retrieve_result(task):
    if not task.cancelled():
        task.exception()


async def cancel_and_drain(tasks, *, timeout=None) -> bool:
    """Cancel then join owned tasks without an unbounded wait_for handshake.

    False means a cancellation-resistant task is still running: callers must not
    concurrently close the iterator it is advancing. External cancellation is
    deliberately not caught.
    """
    tasks = set(tasks)
    if not tasks:
        return True
    for task in tasks:
        if not task.done():
            task.cancel()
    done, pending = await asyncio.wait(
        tasks, timeout=CLEANUP_TIMEOUT_SECONDS if timeout is None else timeout)
    if done:
        await asyncio.gather(*done, return_exceptions=True)
    for task in pending:
        task.add_done_callback(_retrieve_result)
    if pending:
        logger.warning("Streaming cleanup timed out for %d owned tasks", len(pending))
    return not pending


async def close_stream(stream) -> None:
    """Close async iterators and SDK streams, tolerating minimal test doubles."""
    close = getattr(stream, 'aclose', None) or getattr(stream, 'close', None)
    if close is None:
        return
    try:
        result = close()
        if not inspect.isawaitable(result):
            return
        task = asyncio.ensure_future(result)
        try:
            done, _ = await asyncio.wait({task}, timeout=CLEANUP_TIMEOUT_SECONDS)
        except BaseException:
            task.cancel()
            task.add_done_callback(_retrieve_result)
            raise
        if done:
            await task
        else:
            task.cancel()
            task.add_done_callback(_retrieve_result)
            logger.warning("Streaming resource close timed out")
    except Exception:
        # A failed close must never replace a provider/persistence exception.
        logger.warning("Streaming resource close failed", exc_info=True)
