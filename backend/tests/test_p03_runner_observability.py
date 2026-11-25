"""P03 telemetry reports the real in-process queue and shutdown boundary."""
import asyncio
import unittest

from app.services.background_runner import BackgroundTaskRunner


class RunnerObservabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_queue_wait_and_running_are_visible_without_dropping_work(self):
        runner = BackgroundTaskRunner("observed", max_concurrency=2)
        release = asyncio.Event()
        async def work():
            await release.wait()
        for key in range(20):
            runner.submit(key, work)
        await asyncio.sleep(.01)
        state = runner.snapshot()
        self.assertEqual((state["pending"], state["running"], state["queued"]), (20, 2, 18))
        self.assertEqual(state["submitted"], 20)
        self.assertEqual(state["peak_pending"], 20)
        self.assertGreater(state["oldest_queued_seconds"], 0)
        self.assertEqual(state["skipped"], 0)
        self.assertFalse(state["durable"])
        release.set()
        await runner.drain(1)
        state = runner.snapshot()
        self.assertEqual((state["pending"], state["running"], state["queued"]), (0, 0, 0))
        self.assertEqual((state["completed"], state["failed"], state["cancelled"]), (20, 0, 0))
        self.assertGreater(state["queue_wait_seconds_max"], 0)
        self.assertGreater(state["queue_wait_seconds_mean"], 0)
        self.assertEqual(runner._keys, {})

    async def test_failure_and_shutdown_are_distinct_and_new_runner_has_no_recovery(self):
        runner = BackgroundTaskRunner("failure", max_concurrency=2)
        async def failed():
            raise RuntimeError("synthetic failure")
        async def blocked():
            await asyncio.Event().wait()
        runner.submit("failed", failed)
        for key in range(3):
            runner.submit(key, blocked)
        await asyncio.sleep(.01)
        await runner.drain(0)
        state = runner.snapshot()
        self.assertEqual((state["failed"], state["cancelled"], state["completed"]), (1, 3, 0))
        self.assertEqual(state["pending"], 0)
        self.assertEqual(runner._keys, {})
        restarted = BackgroundTaskRunner("failure", max_concurrency=2)
        self.assertEqual(restarted.snapshot()["submitted"], 0)
        self.assertEqual(restarted.pending_count, 0)

    async def test_cancel_before_first_instruction_cleans_key_and_counts_cancellation(self):
        runner = BackgroundTaskRunner("immediate-cancel", max_concurrency=1)
        called = False
        async def work():
            nonlocal called
            called = True
        task = runner.submit("same-key", work)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0)
        self.assertFalse(called)
        self.assertEqual(runner._keys, {})
        self.assertEqual(runner.snapshot()["cancelled"], 1)
        self.assertEqual(runner.snapshot()["started"], 0)
        runner.submit("same-key", work)
        await runner.drain(1)
        self.assertTrue(called)
        self.assertEqual(runner.snapshot()["completed"], 1)
