"""SMTP-only mail delivery. Network I/O always runs outside the SQL transaction."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import urlparse

from starlette.concurrency import run_in_threadpool

from app.config import settings

logger = logging.getLogger(__name__)


def mail_enabled() -> bool:
    url = urlparse(settings.PUBLIC_BASE_URL.strip())
    return bool(
        settings.SMTP_HOST.strip()
        and parseaddr(settings.SMTP_FROM)[1]
        and url.scheme in {"https", "http"}
        and url.netloc
        and not url.username and not url.password
    )


def _send_mail_blocking(to: str, subject: str, text: str, html: str | None) -> None:
    message = EmailMessage()
    message["From"] = settings.SMTP_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)
    if html is not None:
        message.add_alternative(html, subtype="html")
    host = settings.SMTP_HOST.strip()
    security = settings.SMTP_SECURITY
    timeout = settings.SMTP_TIMEOUT_SECONDS
    if security == "none" and settings.SMTP_USERNAME and host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("SMTP credentials require a secure transport outside localhost")
    smtp_factory = smtplib.SMTP_SSL if security == "ssl" else smtplib.SMTP
    kwargs = {"host": host, "port": settings.SMTP_PORT, "timeout": timeout}
    if security == "ssl":
        kwargs["context"] = ssl.create_default_context()
    with smtp_factory(**kwargs) as smtp:
        if security == "starttls":
            smtp.starttls(context=ssl.create_default_context())
        if settings.SMTP_USERNAME:
            smtp.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
        smtp.send_message(message)


async def send_mail(to: str, subject: str, text: str, html: str | None = None) -> None:
    """Raise a sanitized error; never log recipient address, raw link, token or SMTP auth."""
    if not mail_enabled():
        raise RuntimeError("email_disabled")
    try:
        await run_in_threadpool(_send_mail_blocking, to, subject, text, html)
    except Exception as exc:
        domain = to.rsplit("@", 1)[-1].lower()[:80] if "@" in to else "(invalid)"
        logger.warning("SMTP delivery failed: recipient_domain=%s error_type=%s",
                       domain, type(exc).__name__)
        raise RuntimeError(type(exc).__name__) from None


async def safe_send_mail(to: str, subject: str, text: str, html: str | None = None) -> None:
    """For security alerts/registration, best-effort only: never undo account actions."""
    try:
        await send_mail(to, subject, text, html)
    except Exception:
        pass
