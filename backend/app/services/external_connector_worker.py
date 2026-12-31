"""Lifecycle worker that recovers external receipts from the database."""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.external_focus_projection import ExternalLeaseLost, project_external_focus_receipt
from app.services.external_inbox_queue import claim_next_external_receipt, record_external_projection_failure
from app.services.worker_cleanup import stop_worker_tasks

logger = logging.getLogger(__name__)
_OUTCOMES = ("processed", "retry_scheduled", "dead_lettered", "quarantined", "revoked", "paused", "fenced")


class ExternalConnectorWorker:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        poll_interval_seconds: float = 2.0,
        batch_size: int = 20,
        lease_seconds: int = 30,
        max_attempts: int = 5,
        retry_base_seconds: int = 5,
    ) -> None:
        self._sessions = sessions
        self._poll_interval = poll_interval_seconds
        self._batch_size = batch_size
        self._lease_seconds = lease_seconds
        self._max_attempts = max_attempts
        self._retry_base_seconds = retry_base_seconds
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._poll_failed = False
        self._polls = 0
        self._poll_failures = 0
        self._totals = dict.fromkeys(("claimed", *_OUTCOMES), 0)

    def snapshot(self) -> dict[str, int | bool]:
        running = self._task is not None and not self._task.done()
        return {
            "running": running, "healthy": running and not self._poll_failed,
            "polls": self._polls, "poll_failures": self._poll_failures, **self._totals,
        }

    async def run_once(self) -> dict[str, int]:
        totals = dict.fromkeys(self._totals, 0)
        for _ in range(self._batch_size):
            if self._stop.is_set():
                break
            async with self._sessions.begin() as db:
                claim = await claim_next_external_receipt(
                    db, lease_seconds=self._lease_seconds, max_attempts=self._max_attempts,
                )
            if claim is None:
                break
            if claim.lease_token is None:
                totals["dead_lettered"] += 1
                logger.warning("External connector receipt attempt budget exhausted id=%s", claim.receipt_id)
                continue
            totals["claimed"] += 1
            try:
                async with self._sessions.begin() as db:
                    outcome = await project_external_focus_receipt(db, claim)
            except ExternalLeaseLost:
                outcome = "fenced"
            except Exception as exc:
                # The projection transaction rolled back before this failure
                # update. Only the still-current attempt may write retry state.
                async with self._sessions.begin() as db:
                    outcome = await record_external_projection_failure(
                        db, claim, max_attempts=self._max_attempts,
                        retry_base_seconds=self._retry_base_seconds,
                    )
                logger.warning(
                    "External connector projection id=%s outcome=%s error_type=%s",
                    claim.receipt_id, outcome, type(exc).__name__,
                )
            totals[outcome] += 1
        for key, count in totals.items():
            self._totals[key] += count
        return totals

    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._poll_failed = False
        self._task = asyncio.create_task(self._run(), name="external-connector-inbox")

    async def stop(self, *, grace_seconds: float = 5.0, cancel_seconds: float = 2.0) -> None:
        self._stop.set()
        self._wake.set()
        await stop_worker_tasks(
            [self._task], grace_seconds=grace_seconds, cancel_seconds=cancel_seconds)
        self._task = None

    async def _run(self) -> None:
        base_interval = self._poll_interval
        max_idle_interval = min(30.0, base_interval * 15.0)
        current_interval = base_interval
        while not self._stop.is_set():
            self._wake.clear()
            self._polls += 1
            had_work = False
            try:
                result = await self.run_once()
                had_work = bool(isinstance(result, dict) and any(int(v or 0) > 0 for v in result.values()))
            except Exception as exc:
                self._poll_failures += 1
                self._poll_failed = True
                logger.warning("External connector poll failed error_type=%s", type(exc).__name__)
            else:
                self._poll_failed = False
            current_interval = base_interval if had_work else min(max_idle_interval, current_interval * 2.0)
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=current_interval)
                # Explicit wake signal immediately resets to fast polling.
                current_interval = base_interval
            except asyncio.TimeoutError:
                pass
