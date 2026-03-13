"""Slack message sending wrapper for AI-PR notifications."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import structlog
from slack_sdk.web.async_client import AsyncWebClient

logger = structlog.get_logger()


class SlackNotifier:
    """Slack message sending via Bot Token or Incoming Webhook."""

    def __init__(
        self,
        bot_token: str | None = None,
        webhook_url: str | None = None,
    ) -> None:
        self.client = AsyncWebClient(token=bot_token) if bot_token else None
        self.webhook_url = webhook_url

    # ------------------------------------------------------------------
    # Direct messages
    # ------------------------------------------------------------------

    async def send_dm(self, user_id: str, text: str) -> bool:
        """Send a Slack direct message to *user_id*.

        Opens a DM channel via ``conversations.open`` and then posts
        the message with ``chat.postMessage``.

        Returns ``True`` on success, ``False`` otherwise.
        """
        if self.client is None:
            logger.warning("slack_dm_skipped", reason="no bot_token configured")
            return False

        try:
            # Open (or reuse) a DM channel with the target user.
            conv_resp = await self.client.conversations_open(users=[user_id])
            channel_id = conv_resp["channel"]["id"]

            # Post the message into the DM channel.
            await self.client.chat_postMessage(channel=channel_id, text=text)

            logger.info("slack_dm_sent", user_id=user_id)
            return True

        except Exception as exc:
            logger.error(
                "slack_dm_failed",
                user_id=user_id,
                error=str(exc),
            )
            return False

    # ------------------------------------------------------------------
    # Channel messages
    # ------------------------------------------------------------------

    async def send_channel_message(self, channel: str, text: str) -> bool:
        """Post a message to a Slack channel (by name or ID).

        Returns ``True`` on success, ``False`` otherwise.
        """
        if self.client is None:
            logger.warning(
                "slack_channel_skipped", reason="no bot_token configured"
            )
            return False

        try:
            await self.client.chat_postMessage(channel=channel, text=text)
            logger.info("slack_channel_sent", channel=channel)
            return True

        except Exception as exc:
            logger.error(
                "slack_channel_failed",
                channel=channel,
                error=str(exc),
            )
            return False

    # ------------------------------------------------------------------
    # Incoming Webhook
    # ------------------------------------------------------------------

    async def send_webhook(self, text: str) -> bool:
        """Send a message via an Incoming Webhook URL.

        Uses ``httpx`` to POST a JSON payload to the configured
        *webhook_url*.

        Returns ``True`` on success, ``False`` otherwise.
        """
        if not self.webhook_url:
            logger.warning(
                "slack_webhook_skipped", reason="no webhook_url configured"
            )
            return False

        try:
            async with httpx.AsyncClient() as http:
                resp = await http.post(
                    self.webhook_url,
                    json={"text": text},
                    timeout=10.0,
                )
                resp.raise_for_status()

            logger.info("slack_webhook_sent")
            return True

        except Exception as exc:
            logger.error("slack_webhook_failed", error=str(exc))
            return False
