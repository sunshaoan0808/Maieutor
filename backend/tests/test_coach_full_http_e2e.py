"""Isolated real HTTP application acceptance: auth -> coach -> tools -> drafts.

Ported from the original output/s-verify-20261012/full_e2e.py into CI-grade
assertions and local ephemeral storage. The app uses the real OpenAI SDK over
TCP to the strict Starlette relay, not run_turn(stream_transport=...).
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

import httpx
import pytest
import uvicorn

import full_http_e2e_harness as harness

BACKEND_DIR = Path(__file__).resolve().parents[1]


def free_port():
    # Cross-worker safe allocation; see tests/port_alloc.py.
    from port_alloc import allocate_port
    return allocate_port()


def test_full_app_real_sdk_strict_http_flow():
    with tempfile.TemporaryDirectory(prefix='maieutor-s15-app-e2e-') as tmp:
        path = Path(tmp)
        (path / 'data').mkdir()
        llm_port, api_port = free_port(), free_port()
        relay = uvicorn.Server(uvicorn.Config(
            harness.fake, host='127.0.0.1', port=llm_port,
            log_level='error', access_log=False))
        thread = threading.Thread(target=relay.run, daemon=True)
        thread.start()
        log_path = path / 'backend.log'
        harness.FAILURES.clear()
        harness.BODIES.clear()
        from e2e_env import child_env

        env = child_env(ENVIRONMENT='development',
                   DATABASE_URL=f'sqlite+aiosqlite:///{path}/e2e.db',
                   MNEMOX_DATA_DIR=str(path / 'data'),
                   SECRET_KEY=secrets.token_urlsafe(40),
                   AI_KEY_ENCRYPTION_SECRET=secrets.token_urlsafe(40),
                   MCP_ENABLED='false',
                   COACH_IDLE_DIGEST_ENABLED='false',
                   RATE_LIMIT_ENABLED='false')
        with log_path.open('w') as log:
            proc = subprocess.Popen(
                [sys.executable, '-m', 'uvicorn', 'app.main:app',
                 '--host', '127.0.0.1', '--port', str(api_port)],
                cwd=str(BACKEND_DIR), env=env, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True)
            try:
                for _ in range(150):
                    if proc.poll() is not None:
                        raise AssertionError(
                            f'Isolated backend exited: {log_path.read_text()[-2500:]}')
                    try:
                        reply = httpx.get(f'http://127.0.0.1:{api_port}/health', timeout=.5)
                        if reply.status_code < 500:
                            break
                    except (httpx.ConnectError, httpx.TimeoutException):
                        pass
                    time.sleep(.15)
                else:
                    raise AssertionError(
                        f'Isolated backend did not start: {log_path.read_text()[-2500:]}')
                for _ in range(100):
                    if relay.started:
                        break
                    time.sleep(.05)
                assert relay.started, 'Strict local relay did not start'
                asyncio.run(harness.main(f'http://127.0.0.1:{api_port}', llm_port))
                assert not harness.FAILURES, '\n'.join(harness.FAILURES)
                # Prove the app made real HTTP model calls (not synthetic events).
                assert len(harness.BODIES) >= 2
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=3)
                relay.should_exit = True
                thread.join(timeout=7)
