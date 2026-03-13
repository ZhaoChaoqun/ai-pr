"""GitHub username to Slack user ID mapping management."""

from __future__ import annotations

import asyncio
from typing import Any

import structlog

logger = structlog.get_logger()


class UserMapping:
    """Manages the GitHub username -> Slack user ID mapping.

    Parameters
    ----------
    mapping:
        A dict keyed by GitHub login, where each value is a dict
        containing at least ``"slack_id"`` and optionally
        ``"timezone"``::

            {
                "lee-miller": {
                    "slack_id": "U01ABC",
                    "timezone": "America/Los_Angeles",
                },
                ...
            }
    """

    def __init__(self, mapping: dict[str, dict[str, str]]) -> None:
        self._mapping = mapping

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get(self, github_login: str) -> dict[str, str] | None:
        """Return the mapping entry for *github_login*, or ``None``."""
        return self._mapping.get(github_login)

    def list_all(self) -> dict[str, dict[str, str]]:
        """Return the full mapping dictionary (read-only copy)."""
        return dict(self._mapping)

    def add(
        self,
        github_login: str,
        slack_id: str,
        timezone: str = "UTC",
    ) -> None:
        """Add or update a mapping entry."""
        self._mapping[github_login] = {
            "slack_id": slack_id,
            "timezone": timezone,
        }

    def remove(self, github_login: str) -> bool:
        """Remove a mapping entry.  Returns ``True`` if the key existed."""
        if github_login in self._mapping:
            del self._mapping[github_login]
            return True
        return False

    def __contains__(self, github_login: str) -> bool:
        return github_login in self._mapping

    def __len__(self) -> int:
        return len(self._mapping)
