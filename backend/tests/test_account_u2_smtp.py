"""Real SMTP transport without hitting the Internet, using aiosmtpd."""
from __future__ import annotations

import socket
import unittest
from email import policy
from email.parser import BytesParser
from unittest.mock import patch

from aiosmtpd.controller import Controller

from app.config import settings
from app.services.mailer import mail_enabled, send_mail, safe_send_mail
from app.services.mail_templates import verify_email, password_reset


class CollectMessages:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append(BytesParser(policy=policy.default).parsebytes(envelope.content))
        return "250 Message accepted"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class LocalSmtpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handler = CollectMessages()
        self.port = free_port()
        self.controller = Controller(self.handler, hostname="127.0.0.1", port=self.port)
        self.controller.start()
        self.patches = [
            patch.object(settings, "SMTP_HOST", "127.0.0.1"),
            patch.object(settings, "SMTP_PORT", self.port),
            patch.object(settings, "SMTP_FROM", "启问 <no-reply@example.com>"),
            patch.object(settings, "SMTP_SECURITY", "none"),
            patch.object(settings, "SMTP_USERNAME", ""),
            patch.object(settings, "PUBLIC_BASE_URL", "https://maieutor.example.com"),
        ]
        for item in self.patches:
            item.start()

    async def asyncTearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.controller.stop()

    async def test_smtp_sends_localized_plain_and_html_with_trusted_link(self):
        self.assertTrue(mail_enabled())
        token = "fake-token-stored-only-in-memory"
        subject, text, html = verify_email(token, 48, "zh-CN")
        await send_mail("person@example.com", subject, text, html)
        self.assertEqual(len(self.handler.messages), 1)
        msg = self.handler.messages[0]
        self.assertIn("no-reply@example.com", msg["From"])
        self.assertEqual(msg["To"], "person@example.com")
        self.assertEqual(msg["Subject"], "验证你的邮箱")
        plain = msg.get_body(preferencelist=("plain",))
        self.assertIn("https://maieutor.example.com/verify-email?token=" + token,
                      plain.get_content())
        html_part = msg.get_body(preferencelist=("html",))
        self.assertIn("<br>", html_part.get_content())
        self.assertNotIn("<img", html_part.get_content().lower())

        subject, text, html = password_reset("next-token", 30, "en-US")
        await safe_send_mail("other@example.com", subject, text, html)
        self.assertEqual(len(self.handler.messages), 2)
        self.assertIn("Reset your Maieutor password", self.handler.messages[-1]["Subject"])
        self.assertIn("expires in 30 minutes",
                      self.handler.messages[-1].get_body(preferencelist=("plain",)).get_content())


if __name__ == "__main__":
    unittest.main()
