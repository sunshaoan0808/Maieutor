"""Environment hygiene for tests that spawn the real app in a child process.

The app decides "am I a public deployment?" from ambient process state::

    public = ENVIRONMENT in {"prod", "production"} or bool(os.environ["DB_PASSWORD"])

A developer shell that exported ``DB_PASSWORD`` (for example after
``set -a && . ./.env``) therefore turns every spawned server into a public
deployment: plain-http provider URLs are rejected and auth cookies become
``Secure``, so the child answers 401/422 to requests the test expects to
succeed. The failure text ("AI 服务地址必须使用 HTTPS") points at the app, not
at the shell, which makes it expensive to diagnose.

Child processes spawned by tests must therefore start from a clean base and get
only the knobs the test sets explicitly.
"""
from __future__ import annotations

import os

# Ambient keys that silently change deployment policy / database target.
DEPLOYMENT_KEYS = frozenset(
    {
        "DB_PASSWORD",
        "DATABASE_URL",
        "ENVIRONMENT",
        "SECRET_KEY",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB",
        "POSTGRES_HOST",
        "AI_KEY_ENCRYPTION_SECRET",
        "ALLOW_PRIVATE_AI_ENDPOINTS",
    }
)


def child_env(**overrides: str | None) -> dict[str, str]:
    """Return ``os.environ`` minus deployment-critical keys, plus overrides.

    ``None`` values in ``overrides`` mean "make sure this key is absent".
    """
    env = {key: value for key, value in os.environ.items() if key not in DEPLOYMENT_KEYS}
    for key, value in overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env
