"""Reviewer nudge engine for AI-PR.

Sends Slack DM reminders to reviewers who have not yet reviewed a PR,
respecting configurable limits (max nudge count, interval, working
hours).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import structlog

from ai_pr.notify.slack import SlackNotifier
from ai_pr.nudge.user_mapping import UserMapping

logger = structlog.get_logger()


class NudgeEngine:
    """Reviewer nudge engine.

    Parameters
    ----------
    slack:
        :class:`SlackNotifier` used to deliver DM reminders.
    db:
        Database instance (``ai_pr.db.Database``).  Typed as ``Any``
        to avoid circular imports.
    config:
        Top-level :class:`Config` object (typed as ``Any`` to avoid
        circular imports).
    """

    def __init__(
        self,
        slack: SlackNotifier,
        db: Any,
        config: Any,
    ) -> None:
        self.slack = slack
        self.db = db
        self.config = config

        # Build a UserMapping helper from the config's list of
        # nudge.user_mapping entries.
        raw_mapping: dict[str, dict[str, str]] = {}
        for entry in getattr(config.nudge, "user_mapping", []):
            raw_mapping[entry.github_login] = {
                "slack_id": entry.slack_id,
                "timezone": entry.timezone,
            }
        self.user_mapping = UserMapping(raw_mapping)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def nudge_pending_reviewers(
        self,
        pr_id: int,
        pending_reviewers: list[str],
    ) -> list[str]:
        """Send Slack DMs to reviewers who have not reviewed *pr_id*.

        Returns
        -------
        list[str]
            The GitHub logins that were successfully nudged.
        """
        pr = self.db.get_pr(pr_id)
        if pr is None:
            logger.warning("nudge_pr_not_found", pr_id=pr_id)
            return []

        nudged: list[str] = []

        for reviewer_login in pending_reviewers:
            mapping = self.user_mapping.get(reviewer_login)
            if mapping is None:
                logger.debug(
                    "nudge_no_mapping",
                    reviewer=reviewer_login,
                )
                continue

            # -- max nudge count -------------------------------------------
            record = self.db.get_nudge_record(pr_id, reviewer_login)
            max_nudges = self.config.nudge.max_nudges_per_reviewer
            if record and record["nudge_count"] >= max_nudges:
                logger.debug(
                    "nudge_limit_reached",
                    reviewer=reviewer_login,
                    count=record["nudge_count"],
                )
                continue

            # -- nudge interval --------------------------------------------
            if record and record.get("last_nudged_at"):
                try:
                    last_nudged = datetime.fromisoformat(
                        record["last_nudged_at"]
                    )
                    if last_nudged.tzinfo is None:
                        last_nudged = last_nudged.replace(tzinfo=timezone.utc)
                    elapsed = (
                        datetime.now(timezone.utc) - last_nudged
                    ).total_seconds()
                    if elapsed < self.config.nudge.nudge_interval:
                        logger.debug(
                            "nudge_interval_not_reached",
                            reviewer=reviewer_login,
                            elapsed=elapsed,
                        )
                        continue
                except (ValueError, TypeError):
                    pass

            # -- working hours ---------------------------------------------
            if self.config.nudge.respect_working_hours:
                tz_str = mapping.get("timezone", "UTC")
                if not self._is_working_hours(tz_str):
                    logger.debug(
                        "nudge_outside_working_hours",
                        reviewer=reviewer_login,
                        timezone=tz_str,
                    )
                    continue

            # -- send DM ---------------------------------------------------
            message = self._render_message(pr, reviewer_login)
            success = await self.slack.send_dm(mapping["slack_id"], message)

            if success:
                self.db.upsert_nudge_record(
                    pr_id, reviewer_login, mapping["slack_id"]
                )
                self.db.log_audit(
                    pr_id,
                    "nudge_sent",
                    {
                        "reviewer": reviewer_login,
                        "slack_id": mapping["slack_id"],
                    },
                )
                nudged.append(reviewer_login)
                logger.info(
                    "nudge_sent",
                    pr_id=pr_id,
                    reviewer=reviewer_login,
                )

        return nudged

    # ------------------------------------------------------------------
    # Working-hours check
    # ------------------------------------------------------------------

    def _is_working_hours(self, timezone_str: str) -> bool:
        """Return ``True`` if the current time falls within working hours
        for the given *timezone_str*.

        Uses :mod:`zoneinfo` for timezone resolution and honours the
        ``nudge.default_working_hours`` config value (e.g. ``"09:00-18:00"``).
        Weekends are always considered non-working.
        """
        try:
            tz = ZoneInfo(timezone_str)
        except (KeyError, Exception):
            # Fall back to UTC on invalid timezone.
            tz = ZoneInfo("UTC")

        now = datetime.now(tz)

        # Weekends (Saturday=5, Sunday=6).
        if now.weekday() >= 5:
            return False

        start_hour, end_hour = self._parse_hours(
            self.config.nudge.default_working_hours
        )
        return start_hour <= now.hour < end_hour

    @staticmethod
    def _parse_hours(hours_str: str) -> tuple[int, int]:
        """Parse a ``"HH:MM-HH:MM"`` string into ``(start_hour, end_hour)``.

        Only the hour component is used.
        """
        try:
            start_s, end_s = hours_str.split("-")
            start_hour = int(start_s.strip().split(":")[0])
            end_hour = int(end_s.strip().split(":")[0])
            return start_hour, end_hour
        except (ValueError, IndexError):
            # Safe default: 09:00 -- 18:00
            return 9, 18

    # ------------------------------------------------------------------
    # Message rendering
    # ------------------------------------------------------------------

    def _render_message(self, pr: dict[str, Any], reviewer_login: str) -> str:
        """Render the nudge message using the configured template."""
        template: str = self.config.nudge.message_template

        # Calculate how many hours the PR has been waiting.
        created_at_str = pr.get("created_at", "")
        try:
            created_at = datetime.fromisoformat(created_at_str)
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            wait_hours = (
                datetime.now(timezone.utc) - created_at
            ).total_seconds() / 3600
        except (ValueError, TypeError):
            wait_hours = 0

        return template.format(
            reviewer_name=reviewer_login,
            pr_url=pr.get("pr_url", ""),
            pr_title=pr.get("pr_title", ""),
            author_name=pr.get("author", ""),
            wait_hours=f"{wait_hours:.0f}",
        )
