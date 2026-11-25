"""Plain, localized emails with deployment-root links only (never the Host header)."""
from __future__ import annotations

from html import escape
from urllib.parse import quote

from app.config import settings


def _english(locale: str) -> bool:
    return str(locale or "").startswith("en")


def _link(path: str, token: str) -> str:
    return f"{settings.PUBLIC_BASE_URL.rstrip('/')}{path}?token={quote(token, safe='')}"


def _make(subject: str, body: str) -> tuple[str, str, str]:
    return subject, body, (
        '<!doctype html><html><body style="font-family:system-ui,sans-serif;line-height:1.7">'
        f'<p>{escape(body).replace(chr(10), "<br>")}</p>'
        '</body></html>'
    )


def password_reset(token: str, minutes: int, locale: str) -> tuple[str, str, str]:
    link = _link("/reset-password", token)
    if _english(locale):
        return _make("Reset your Maieutor password",
                     f"Use the following one-time link to reset your password. "
                     f"It expires in {minutes} minutes.\n{link}\n\n"
                     "If this wasn't you, ignore this email.")
    return _make("重置你的启问密码",
                 f"使用下面的一次性链接重置启问密码。链接 {minutes} 分钟内有效，只能使用一次。\n{link}\n\n"
                 "如果不是你本人操作，忽略这封邮件即可。")


def verify_email(token: str, hours: int, locale: str, *, change: bool = False) -> tuple[str, str, str]:
    link = _link("/verify-email", token)
    if _english(locale):
        return _make("Confirm your new email" if change else "Verify your email",
                     f"Open this one-time link to {'confirm the new address' if change else 'verify this address'}. "
                     f"It expires in {hours} hours.\n{link}\n\n"
                     "If this wasn't you, ignore this email.")
    return _make("确认你的新邮箱" if change else "验证你的邮箱",
                 f"打开下面的一次性链接{'确认新邮箱' if change else '验证这个邮箱'}。"
                 f"链接 {hours} 小时内有效。\n{link}\n\n如果不是你本人操作，忽略这封邮件即可。")


def security_alert(locale: str, *, reason: str) -> tuple[str, str, str]:
    if _english(locale):
        subject = "Your Maieutor password was changed" if reason == "password" else "Email change requested"
        body = ("Your Maieutor password has been changed." if reason == "password"
                else "A change to your Maieutor account's email address was requested.")
        return _make(subject, body +
                     "\nIf this wasn't you, change your password immediately and contact the site administrator.")
    subject = "你的启问密码已修改" if reason == "password" else "启问邮箱修改申请提醒"
    body = "你的启问账号密码已经修改。" if reason == "password" else "有人申请修改你的启问账号邮箱。"
    return _make(subject, body + "\n如果不是你本人操作，请立即修改密码，并联系站点管理员。")


def test_mail(locale: str) -> tuple[str, str, str]:
    if _english(locale):
        return _make("Maieutor test email",
                     "Email delivery for this Maieutor instance is working. "
                     "This message was sent by the site administrator.")
    return _make("启问测试邮件",
                 "这是一封由站点管理员发出的启问测试邮件。收到这封邮件说明当前站点邮件发送功能正常。")
