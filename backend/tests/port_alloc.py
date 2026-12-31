"""Cross-worker-safe local port allocation for HTTP E2E tests.

Several suites spin up a real ``uvicorn``/SMTP server on ``127.0.0.1`` and hand
it a port they discovered by binding ``('127.0.0.1', 0)`` and closing the socket
again. That "discover then release" pattern races in two ways:

* two xdist workers can be handed the same ephemeral port between the probe and
  the real bind, which surfaces as ``EADDRINUSE`` in the server subprocess;
* on hosts with a narrow ``net.ipv4.ip_local_port_range`` (this box: 1000 ports)
  a suite that makes thousands of short-lived connections can exhaust the
  ephemeral range entirely, so even ``bind(..., 0)`` fails with
  ``EADDRINUSE`` — previously reported as "no free local port available".

This module fixes both by (a) retrying the probe with backoff and (b) recording
every handed-out port in a file protected by ``flock`` so no two concurrent
workers pick the same one within ``_RESERVED_TTL`` seconds.
"""
from __future__ import annotations

import errno
import fcntl
import os
import socket
import tempfile
import time

_LOCK_PATH = os.path.join(tempfile.gettempdir(), "maieutor-test-ports.lock")
_REGISTRY_PATH = os.path.join(tempfile.gettempdir(), "maieutor-test-ports.registry")
_RESERVED_TTL = 180.0
_ATTEMPTS = 60
# This host's ephemeral range is only 43000-43999 (1000 ports).  Under xdist
# the suite can hold every ephemeral port in TIME_WAIT, so bind(..., 0) keeps
# failing with EADDRINUSE even though a dedicated test port would be free.
# After a few normal probes, fall back to an explicit range outside the
# ephemeral range (still serialized by flock + registry).
_EPHEMERAL_PROBES = 8
_FALLBACK_PORT_START = 45000
_FALLBACK_PORT_END = 45999


def _load_recent(now: float) -> dict[int, float]:
    recent: dict[int, float] = {}
    try:
        with open(_REGISTRY_PATH, encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) != 2:
                    continue
                try:
                    port, stamp = int(parts[0]), float(parts[1])
                except ValueError:
                    continue
                if now - stamp <= _RESERVED_TTL:
                    recent[port] = stamp
    except FileNotFoundError:
        pass
    return recent


def _store_recent(entries: dict[int, float]) -> None:
    tmp = f"{_REGISTRY_PATH}.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as fh:
        for port, stamp in sorted(entries.items()):
            fh.write(f"{port} {stamp}\n")
    os.replace(tmp, _REGISTRY_PATH)


def allocate_port(host: str = "127.0.0.1") -> int:
    """Return a TCP port that no other test process is currently using.

    Raises ``RuntimeError`` only after ``_ATTEMPTS`` failed probe attempts.
    """
    last_error: OSError | None = None
    for attempt in range(_ATTEMPTS):
        with open(_LOCK_PATH, "a+", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                now = time.time()
                recent = _load_recent(now)
                port = None
                if attempt < _EPHEMERAL_PROBES:
                    candidates: tuple[int, ...] = (0,)
                else:
                    # Scan from a pid-derived offset so concurrent workers do
                    # not all retry the same candidate after an EADDRINUSE.
                    start = _FALLBACK_PORT_START + (os.getpid() % 997)
                    candidates = tuple(
                        _FALLBACK_PORT_START
                        + (offset % (_FALLBACK_PORT_END - _FALLBACK_PORT_START + 1))
                        for offset in range(
                            start - _FALLBACK_PORT_START,
                            start - _FALLBACK_PORT_START
                            + (_FALLBACK_PORT_END - _FALLBACK_PORT_START + 1),
                        )
                    )
                for candidate in candidates:
                    if candidate and candidate in recent:
                        continue
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    try:
                        sock.bind((host, candidate))
                        port = sock.getsockname()[1]
                    except OSError as exc:
                        last_error = exc
                        port = None
                    finally:
                        sock.close()
                    if port is not None:
                        break
                if port is not None and port not in recent:
                    recent[port] = now
                    _store_recent(recent)
                    return port
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        # Registry hit or transient exhaustion: back off and try a fresh probe.
        time.sleep(min(0.05 * (attempt + 1), 0.5))

    detail = f" (last error: {last_error})" if last_error else ""
    raise RuntimeError(f"no free local port available after {_ATTEMPTS} attempts{detail}")


def is_port_bindable(port: int, host: str = "127.0.0.1") -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
        return True
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, errno.EACCES):
            return False
        raise
    finally:
        sock.close()
