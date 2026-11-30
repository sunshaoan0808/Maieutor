"""Offline lifecycle tests: controlled coroutines only, no providers/services."""
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.agent_job_recovery_service import AgentJobRecoveryWorker
from app.services.agent_runtime_worker import AgentRuntimeWorker
from app.services.external_connector_worker import ExternalConnectorWorker
from app.services.knowledge_projection_worker import KnowledgeProjectionWorker
from app.services.projection_outbox_worker import ProjectionOutboxWorker


WORKERS = (
    AgentJobRecoveryWorker, AgentRuntimeWorker, ExternalConnectorWorker,
    KnowledgeProjectionWorker, ProjectionOutboxWorker,
)


class WorkerLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_graceful_stop_does_not_cancel_cooperative_cycle(self):
        for cls in WORKERS:
            with self.subTest(worker=cls.__name__):
                entered = asyncio.Event()
                worker = cls(MagicMock())
                stop_event = getattr(worker, "_stop_event", None)
                if stop_event is None:
                    stop_event = worker._stop

                async def cooperative():
                    entered.set()
                    await stop_event.wait()

                worker._run = cooperative
                worker.start()
                task = worker._task
                await entered.wait()
                await worker.stop(grace_seconds=0.5, cancel_seconds=0.5)
                self.assertTrue(task.done())
                self.assertFalse(task.cancelled())

    async def test_stop_cancels_slow_cycle_and_joins_cleanup_for_every_worker(self):
        for cls in WORKERS:
            with self.subTest(worker=cls.__name__):
                entered, cleaned = asyncio.Event(), asyncio.Event()

                async def slow():
                    entered.set()
                    try:
                        await asyncio.Event().wait()
                    finally:
                        await asyncio.sleep(0)
                        cleaned.set()

                worker = cls(MagicMock())
                worker._run = slow
                worker.start()
                task = worker._task
                await asyncio.wait_for(entered.wait(), 1)
                await asyncio.wait_for(worker.stop(grace_seconds=0.01, cancel_seconds=0.5), 1)
                self.assertTrue(cleaned.is_set())
                self.assertTrue(task.done())
                self.assertIsNone(worker._task)

    async def test_cancellation_resistance_is_reported_and_owned_not_forgotten(self):
        for cls in WORKERS:
            with self.subTest(worker=cls.__name__):
                entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

                async def resistant():
                    entered.set()
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        cancelled.set()
                        await release.wait()

                worker = cls(MagicMock())
                worker._run = resistant
                worker.start()
                task = worker._task
                await entered.wait()
                try:
                    with self.assertRaisesRegex(TimeoutError, "shutdown incomplete"):
                        await worker.stop(grace_seconds=0.01, cancel_seconds=0.01)
                    self.assertTrue(cancelled.is_set())
                    self.assertIs(worker._task, task)
                    self.assertFalse(task.done())
                    worker.start()
                    self.assertIs(worker._task, task)
                finally:
                    release.set()
                    await task
                    await worker.stop(grace_seconds=0.1, cancel_seconds=0.1)

    async def test_outbox_joins_poller_heartbeat_alert_and_final_write(self):
        worker = ProjectionOutboxWorker(MagicMock(), heartbeat_enabled=True)
        cleaned = []

        async def slow(label):
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.append(label)

        worker._task = asyncio.create_task(slow("poll"))
        worker._heartbeat_task = asyncio.create_task(slow("heartbeat"))
        worker._alert_task = asyncio.create_task(slow("alert"))
        worker._persist_heartbeat = lambda **_: slow("final")
        tasks = [worker._task, worker._heartbeat_task, worker._alert_task]
        await asyncio.sleep(0)
        await worker.stop(grace_seconds=0.01, cancel_seconds=0.5)
        self.assertCountEqual(cleaned, ["poll", "heartbeat", "alert", "final"])
        self.assertTrue(all(task.done() for task in tasks))
        self.assertIsNone(worker._heartbeat_task)

    async def test_shutdown_cancellation_propagates_after_joining_children(self):
        from app.services.worker_cleanup import stop_worker_tasks
        entered, cleaned = asyncio.Event(), asyncio.Event()

        async def slow():
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        child = asyncio.create_task(slow())
        await entered.wait()
        shutdown = asyncio.create_task(stop_worker_tasks(
            [child], grace_seconds=60, cancel_seconds=0.5))
        await asyncio.sleep(0)
        shutdown.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await shutdown
        self.assertTrue(child.done())
        self.assertTrue(cleaned.is_set())

    async def test_recovery_keeps_polling_with_slow_nonreentrant_and_failing_maintenance(self):
        session = AsyncMock()
        factory = MagicMock()
        factory.return_value.__aenter__ = AsyncMock(return_value=session)
        factory.return_value.__aexit__ = AsyncMock(return_value=False)
        worker = AgentJobRecoveryWorker(factory)
        worker._poll_interval_seconds = 0.01
        entered, reaped = asyncio.Event(), asyncio.Event()
        cleaned = asyncio.Event()
        calls = {"long": 0, "reaper": 0, "sleep": 0}

        async def long():
            calls["long"] += 1
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        async def broken():
            calls["sleep"] += 1
            raise RuntimeError("isolated maintenance failure")

        async def reap(*args, **kwargs):
            calls["reaper"] += 1
            if calls["reaper"] == 1:
                raise RuntimeError("transient reaper failure")
            if calls["reaper"] >= 4:
                reaped.set()
            return 1

        worker._run_understanding = long
        worker._run_sleep = broken
        worker._run_consolidation = AsyncMock()
        with patch("app.services.agent_job_recovery_service.recover_expired_agent_kernel_jobs",
                   side_effect=reap), patch(
                       "app.services.agent_job_recovery_service.recover_stale_streaming_turns",
                       new=AsyncMock(return_value=0)):
            worker.start()
            try:
                await asyncio.wait_for(entered.wait(), 1)
                await asyncio.wait_for(reaped.wait(), 1)
                self.assertEqual(calls["long"], 1)
                self.assertGreaterEqual(calls["sleep"], 2)
                self.assertGreaterEqual(worker.snapshot()["recovered_jobs"], 3)
            finally:
                await worker.stop(grace_seconds=0.01, cancel_seconds=0.5)
        self.assertTrue(cleaned.is_set())
        self.assertFalse(worker._maintenance_tasks)
