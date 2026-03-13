"""Email sending wrapper for AI-PR notifications."""

from __future__ import annotations

import asyncio
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

import aiosmtplib
import structlog

logger = structlog.get_logger()


class EmailSender:
    """Async HTML email sender backed by ``aiosmtplib``."""

    def __init__(
        self,
        smtp_host: str,
        smtp_port: int,
        email_from: str,
        *,
        use_tls: bool = True,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port
        self.email_from = email_from
        self.use_tls = use_tls
        self.username = username
        self.password = password

    async def send(self, to: str, subject: str, html_body: str) -> bool:
        """Send an HTML email to *to* with the given *subject*.

        Returns ``True`` on success, ``False`` otherwise.
        """
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = self.email_from
        msg["To"] = to
        msg.attach(MIMEText(html_body, "html"))

        try:
            kwargs: dict[str, Any] = {
                "hostname": self.smtp_host,
                "port": self.smtp_port,
                "use_tls": self.use_tls,
            }
            if self.username and self.password:
                kwargs["username"] = self.username
                kwargs["password"] = self.password

            await aiosmtplib.send(msg, **kwargs)

            logger.info(
                "email_sent",
                to=to,
                subject=subject,
            )
            return True

        except Exception as exc:
            logger.error(
                "email_send_failed",
                to=to,
                subject=subject,
                error=str(exc),
            )
            return False
