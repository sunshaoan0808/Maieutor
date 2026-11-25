"""Request-scoped budget shared by optional memory providers.

SQL validation and the final answering model are intentionally outside this
provider budget; running out of budget must never skip authorization checks.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from app.config import settings

_deadline = ContextVar("memory_provider_deadline", default=None)


@contextmanager
def memory_io_budget():
    proposed = monotonic() + settings.MEMORY_CONTEXT_IO_BUDGET_SECONDS
    inherited = _deadline.get()
    token = _deadline.set(min(proposed, inherited) if inherited is not None else proposed)
    try:
        yield
    finally:
        _deadline.reset(token)


def remaining_timeout(maximum):
    deadline = _deadline.get()
    remaining = float(maximum) if deadline is None else min(float(maximum), deadline - monotonic())
    if remaining <= 0:
        raise TimeoutError("memory_provider_budget_exhausted")
    return remaining
