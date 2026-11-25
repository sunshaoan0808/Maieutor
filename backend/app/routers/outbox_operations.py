"""Private aggregate monitoring for the projection outbox and external inbox."""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import _is_sqlite, get_db
from app.services.external_inbox_queue import external_inbox_metrics
from app.services.projection_outbox_service import (
    get_outbox_operations_snapshot,
    render_outbox_prometheus_metrics,
)


router = APIRouter(include_in_schema=False)


def _require_operations_token(token: str | None) -> None:
    configured = settings.OUTBOX_OPS_TOKEN.strip()
    if not configured or not token or not hmac.compare_digest(token.encode(), configured.encode()):
        # Match a missing route so deployments do not advertise an internal
        # monitoring surface when no operations secret is configured.
        raise HTTPException(status_code=404, detail="Not found")


@router.get("/metrics", response_class=PlainTextResponse)
async def projection_outbox_metrics(
    x_mnemox_ops_token: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> PlainTextResponse:
    """Expose only global numeric outbox metrics for an internal scraper."""
    _require_operations_token(x_mnemox_ops_token)
    snapshot = await get_outbox_operations_snapshot(
        db,
        max_attempts=settings.OUTBOX_WORKER_MAX_ATTEMPTS,
        retry_policy_version=settings.OUTBOX_WORKER_RETRY_POLICY_VERSION,
        backlog_count_threshold=settings.OUTBOX_ALERT_BACKLOG_COUNT_THRESHOLD,
        backlog_age_seconds=settings.OUTBOX_ALERT_BACKLOG_AGE_SECONDS,
        terminal_failure_threshold=settings.OUTBOX_ALERT_TERMINAL_FAILURE_THRESHOLD,
        stale_processing_threshold=settings.OUTBOX_ALERT_STALE_PROCESSING_THRESHOLD,
        heartbeat_ttl_seconds=settings.OUTBOX_WORKER_HEARTBEAT_TTL_SECONDS,
        worker_expected=bool(settings.OUTBOX_WORKER_ENABLED and not _is_sqlite()),
        resolve_retry_policy=False,
        reconcile_terminal_state=False,
    )
    return PlainTextResponse(render_outbox_prometheus_metrics(snapshot))


@router.get("/external-connector/metrics", response_class=PlainTextResponse)
async def external_connector_metrics(
    request: Request,
    x_mnemox_ops_token: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> PlainTextResponse:
    _require_operations_token(x_mnemox_ops_token)
    counts = await external_inbox_metrics(db)
    worker = getattr(request.app.state, "external_connector_worker", None)
    worker_state = worker.snapshot() if worker is not None else {}
    lines = [
        f'mnemox_external_inbox_receipts{{state="{state}"}} {counts[state]}'
        for state in ("accepted", "processing", "processed", "retry_scheduled", "dead_lettered", "quarantined", "revoked")
    ]
    lines.extend(
        f"mnemox_external_inbox_{key} {counts[key]}"
        for key in ("due", "expired_leases", "oldest_due_age_seconds")
    )
    lines.extend([
        f"mnemox_external_inbox_ingest_enabled {int(settings.EXTERNAL_CONNECTOR_INGEST_ENABLED)}",
        f"mnemox_external_inbox_worker_enabled {int(settings.EXTERNAL_CONNECTOR_WORKER_ENABLED)}",
        f"mnemox_external_inbox_worker_running {int(worker_state.get('running', False))}",
        f"mnemox_external_inbox_worker_healthy {int(worker_state.get('healthy', False))}",
        f"mnemox_external_inbox_worker_polls_total {worker_state.get('polls', 0)}",
        f"mnemox_external_inbox_worker_poll_failures_total {worker_state.get('poll_failures', 0)}",
    ])
    alerts = {
        "backlog_age": (
            counts["due"] >= settings.OUTBOX_ALERT_BACKLOG_COUNT_THRESHOLD
            and counts["oldest_due_age_seconds"] >= settings.OUTBOX_ALERT_BACKLOG_AGE_SECONDS
        ),
        "dead_letter": counts["dead_lettered"] >= settings.OUTBOX_ALERT_TERMINAL_FAILURE_THRESHOLD,
        "expired_lease": counts["expired_leases"] >= settings.OUTBOX_ALERT_STALE_PROCESSING_THRESHOLD,
        "worker_unhealthy": settings.EXTERNAL_CONNECTOR_WORKER_ENABLED and not worker_state.get("healthy"),
    }
    lines.extend(f'mnemox_external_inbox_alert{{code="{code}"}} {int(active)}' for code, active in alerts.items())
    return PlainTextResponse("\n".join(lines) + "\n", headers={"Cache-Control": "no-store"})
