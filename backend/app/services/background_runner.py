"""Bounded in-process runner for work that must outlive one HTTP request.

Submitted work survives a client disconnect but not a process restart. Callers
must either keep a recoverable SQL state (for example a ``pending`` projection
that startup recovery re-ingests) or accept that best-effort work may be lost.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Hashable

from app.utils.error_safety import safe_exception_summary

logger = logging.getLogger(__name__)


@dataclass
class _TaskObservation:
    queued_at: float
    started_at: float | None = None
    failed: bool = False


class BackgroundTaskRunner:
    """Run detached tasks with a global concurrency bound and per-key ordering.

    Work sharing a key runs one at a time in submission order, so two chat
    turns of one conversation never enrich the same summary concurrently.
    """

    def __init__(self, name: str, *, max_concurrency: int) -> None:
        self.name = name
        self.max_concurrency = max(1, int(max_concurrency))
        self._loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        # key -> [lock, number of queued or running tasks holding a reference]
        self._keys: dict[Hashable, list] = {}
        self._observations: dict[asyncio.Task, _TaskObservation] = {}
        self._totals = dict(submitted=0, started=0, completed=0, failed=0, cancelled=0)
        self._queue_wait_total = 0.0
        self._queue_wait_max = 0.0
        self._peak_pending = 0

    def _bind_running_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            # asyncio primitives are loop-bound; tests run one loop per case.
            self._loop = loop
            self._semaphore = asyncio.Semaphore(self.max_concurrency)
            self._tasks = set()
            self._keys = {}
            self._observations = {}
            self._totals = dict(submitted=0, started=0, completed=0, failed=0, cancelled=0)
            self._queue_wait_total = self._queue_wait_max = 0.0
            self._peak_pending = 0

    def submit(self, key: Hashable, work: Callable[[], Awaitable[None]]) -> asyncio.Task[None]:
        """Schedule ``work`` and keep a strong reference until it finishes."""
        self._bind_running_loop()
        entry = self._keys.get(key)
        if entry is None:
            entry = self._keys[key] = [asyncio.Lock(), 0]
        entry[1] += 1
        task = asyncio.create_task(self._run(key, entry, work), name=f"{self.name}:{key}")
        self._tasks.add(task)
        self._observations[task] = _TaskObservation(self._loop.time())
        self._totals["submitted"] += 1
        self._peak_pending = max(self._peak_pending, len(self._observations))
        task.add_done_callback(lambda finished: self._finish(finished, key, entry))
        return task

    def _finish(self, task: asyncio.Task, key: Hashable, entry: list) -> None:
        observation = self._observations.pop(task, None)
        self._tasks.discard(task)
        if observation is not None:
            outcome = "cancelled" if task.cancelled() else "failed" if observation.failed else "completed"
            self._totals[outcome] += 1
        # Done callbacks also run when cancellation happens before _run starts.
        entry[1] -= 1
        if entry[1] == 0 and self._keys.get(key) is entry:
            self._keys.pop(key, None)

    async def _run(self, key: Hashable, entry: list, work: Callable[[], Awaitable[None]]) -> None:
        try:
            async with entry[0]:
                async with self._semaphore:
                    observation = self._observations[asyncio.current_task()]
                    observation.started_at = self._loop.time()
                    wait = max(0.0, observation.started_at - observation.queued_at)
                    self._queue_wait_total += wait
                    self._queue_wait_max = max(self._queue_wait_max, wait)
                    self._totals["started"] += 1
                    await work()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._observations[asyncio.current_task()].failed = True
            logger.warning(
                "后台任务失败 runner=%s key=%s: %s",
                self.name,
                key,
                safe_exception_summary(exc),
            )

    @property
    def pending_count(self) -> int:
        return sum(1 for task in self._tasks if not task.done())

    def snapshot(self) -> dict:
        """Read process-local backlog telemetry; it neither admits nor retries work.

        Pending includes queued and running work. Waits use monotonic seconds;
        counters reset with a new runner/event loop and are not durable receipts.
        """
        now = self._loop.time() if self._loop is not None else 0.0
        active = [state for task, state in self._observations.items() if not task.done()]
        queued = [state for state in active if state.started_at is None]
        return {
            "runner": self.name, "max_concurrency": self.max_concurrency,
            **self._totals,
            "pending": len(active), "queued": len(queued),
            "running": len(active) - len(queued), "peak_pending": self._peak_pending,
            "oldest_queued_seconds": max((now - state.queued_at for state in queued), default=0.0),
            "queue_wait_seconds_total": self._queue_wait_total,
            "queue_wait_seconds_max": self._queue_wait_max,
            "queue_wait_seconds_mean": self._queue_wait_total / max(1, self._totals["started"]),
            "skipped": 0,  # this runner has no drop/coalescing/admission policy
            "durable": False,
        }

    async def drain(self, timeout: float) -> None:
        """Wait for in-flight work, then cancel whatever outlives ``timeout``."""
        if self._loop is not asyncio.get_running_loop():
            return
        tasks = [task for task in self._tasks if not task.done()]
        if not tasks:
            return
        _done, still_running = await asyncio.wait(tasks, timeout=max(0.0, float(timeout)))
        for task in still_running:
            task.cancel()
        if still_running:
            logger.warning("后台任务在关闭时被取消 runner=%s count=%d", self.name, len(still_running))
            await asyncio.gather(*still_running, return_exceptions=True)


# Post-turn chat enrichment calls model providers; keep bursts bounded.
chat_turn_enrichment_runner = BackgroundTaskRunner("chat-turn-enrichment", max_concurrency=4)
# Material vectorization calls the embedding provider for every chunk.
material_projection_runner = BackgroundTaskRunner("material-projection", max_concurrency=2)
# Chapter challenge/quiz generation starts after the HTTP response is sent.
chapter_generation_runner = BackgroundTaskRunner("chapter-generation", max_concurrency=4)
# Review auto-tagging calls external LLM providers for Anki cards & wrong questions.
review_auto_tag_runner = BackgroundTaskRunner("review-auto-tag", max_concurrency=4)


async def drain_background_runners(timeout: float) -> None:
    """Give request-detached work a bounded grace period during shutdown."""
    from app.services.account_export import account_export_runner
    from app.services.account_deletion import account_deletion_runner
    await asyncio.gather(
        chat_turn_enrichment_runner.drain(timeout),
        material_projection_runner.drain(timeout),
        chapter_generation_runner.drain(timeout),
        review_auto_tag_runner.drain(timeout),
        account_export_runner.drain(timeout),
        account_deletion_runner.drain(timeout),
    )
