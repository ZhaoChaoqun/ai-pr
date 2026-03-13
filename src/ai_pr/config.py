"""Configuration loading for AI-PR.

Reads TOML configuration from ``~/.ai-pr/ai-pr.toml`` (or a custom path
supplied via the *AI_PR_CONFIG* environment variable / function argument),
validates the structure, and returns a typed :class:`Config` instance.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ai_pr.models import RepoConfig

# ---------------------------------------------------------------------------
# Default configuration path
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG_DIR = Path.home() / ".ai-pr"
_DEFAULT_CONFIG_PATH = _DEFAULT_CONFIG_DIR / "ai-pr.toml"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ConfigError(Exception):
    """Raised when the configuration file is missing or invalid."""


# ---------------------------------------------------------------------------
# Helper – known bot entry
# ---------------------------------------------------------------------------


@dataclass
class KnownBot:
    """Description of a known bot reviewer."""

    name: str
    type: str = "code_review"
    priority: str = "medium"


# ---------------------------------------------------------------------------
# Helper – nudge user mapping entry
# ---------------------------------------------------------------------------


@dataclass
class UserMapping:
    """Mapping from a GitHub login to Slack metadata."""

    github_login: str
    slack_id: str
    timezone: str = "UTC"


# ---------------------------------------------------------------------------
# Configuration section dataclasses
# ---------------------------------------------------------------------------


@dataclass
class GithubConfig:
    """[github] section -- currently a placeholder (token comes from gh CLI)."""


@dataclass
class MonitorConfig:
    """[monitor] section."""

    mode: str = "polling"
    poll_interval: int = 300
    active_hours: str = "22:00-09:00"


@dataclass
class AutoFixConfig:
    """[auto_fix] section."""

    enabled: bool = True
    run_tests: bool = True
    max_retries: int = 3
    commit_prefix: str = "fix(review):"


@dataclass
class BotReviewersConfig:
    """[bot_reviewers] section."""

    enabled: bool = True
    max_rounds_per_bot: int = 3
    auto_resolve: bool = True
    handle_false_positives: bool = True
    known_bots: list[KnownBot] = field(default_factory=list)


@dataclass
class AutoMergeConfig:
    """[auto_merge] section."""

    enabled: bool = False
    required_approvals: int = 1
    wait_for_ci: bool = True
    merge_method: str = "squash"


@dataclass
class NotificationConfig:
    """[notification] section."""

    channels: list[str] = field(default_factory=lambda: ["slack"])
    slack_webhook: str = ""
    slack_bot_token: str = ""


@dataclass
class DigestConfig:
    """[digest] section."""

    enabled: bool = False
    send_time: str = "09:00"
    timezone: str = "Asia/Shanghai"
    channel: str = "email"
    email_to: str = ""
    email_from: str = ""
    smtp_host: str = ""
    smtp_port: int = 587


@dataclass
class NudgeConfig:
    """[nudge] section."""

    enabled: bool = False
    wait_before_nudge: int = 14400
    nudge_interval: int = 28800
    max_nudges_per_reviewer: int = 3
    respect_working_hours: bool = True
    default_working_hours: str = "09:00-18:00"
    message_template: str = (
        "Hello @{reviewer_name}\n"
        "I have a pull request pending your review and approval.\n"
        "Could you kindly help review and approve this PR when you have a moment?\n"
        "{pr_url}"
    )
    user_mapping: list[UserMapping] = field(default_factory=list)


@dataclass
class SafetyConfig:
    """[safety] section."""

    max_files_changed: int = 10
    max_lines_changed: int = 200
    require_test_pass: bool = True
    blocked_paths: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Top-level Config
# ---------------------------------------------------------------------------


@dataclass
class Config:
    """Root configuration object returned by :func:`load_config`."""

    github: GithubConfig = field(default_factory=GithubConfig)
    repos: list[RepoConfig] = field(default_factory=list)
    monitor: MonitorConfig = field(default_factory=MonitorConfig)
    auto_fix: AutoFixConfig = field(default_factory=AutoFixConfig)
    bot_reviewers: BotReviewersConfig = field(default_factory=BotReviewersConfig)
    auto_merge: AutoMergeConfig = field(default_factory=AutoMergeConfig)
    notification: NotificationConfig = field(default_factory=NotificationConfig)
    digest: DigestConfig = field(default_factory=DigestConfig)
    nudge: NudgeConfig = field(default_factory=NudgeConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _resolve_config_path(path: str | None) -> Path:
    """Determine which config file to load.

    Priority:
    1. Explicit *path* argument
    2. ``AI_PR_CONFIG`` environment variable
    3. Default ``~/.ai-pr/ai-pr.toml``
    """
    if path is not None:
        return Path(path)
    env = os.environ.get("AI_PR_CONFIG")
    if env:
        return Path(env)
    return _DEFAULT_CONFIG_PATH


def _get(data: dict[str, Any], key: str, expected_type: type, default: Any = None) -> Any:
    """Get a value from *data* with optional type checking."""
    value = data.get(key, default)
    if value is not None and not isinstance(value, expected_type):
        raise ConfigError(
            f"Configuration key '{key}' must be of type {expected_type.__name__}, "
            f"got {type(value).__name__}"
        )
    return value


def _parse_repos(raw_repos: list[dict[str, Any]]) -> list[RepoConfig]:
    """Parse the ``[[repos]]`` array into :class:`RepoConfig` instances."""
    result: list[RepoConfig] = []
    for idx, entry in enumerate(raw_repos):
        name = entry.get("name")
        if not name or not isinstance(name, str):
            raise ConfigError(f"repos[{idx}].name is required and must be a string")
        if "/" not in name:
            raise ConfigError(
                f"repos[{idx}].name must be in 'owner/repo' format, got '{name}'"
            )

        local_path = entry.get("local_path")
        if not local_path or not isinstance(local_path, str):
            raise ConfigError(
                f"repos[{idx}].local_path is required and must be a string"
            )

        gh_account = entry.get("gh_account")
        if not gh_account or not isinstance(gh_account, str):
            raise ConfigError(
                f"repos[{idx}].gh_account is required and must be a string"
            )

        test_command = entry.get("test_command", "")

        result.append(
            RepoConfig(
                name=name,
                local_path=Path(local_path),
                gh_account=gh_account,
                test_command=test_command,
            )
        )
    return result


def _parse_known_bots(raw: dict[str, Any]) -> list[KnownBot]:
    """Parse ``[bot_reviewers.known_bots]`` mapping."""
    bots: list[KnownBot] = []
    for bot_name, attrs in raw.items():
        if isinstance(attrs, dict):
            bots.append(
                KnownBot(
                    name=bot_name,
                    type=attrs.get("type", "code_review"),
                    priority=attrs.get("priority", "medium"),
                )
            )
        else:
            bots.append(KnownBot(name=bot_name))
    return bots


def _parse_user_mapping(raw: dict[str, Any]) -> list[UserMapping]:
    """Parse ``[nudge.user_mapping]`` mapping."""
    mappings: list[UserMapping] = []
    for github_login, attrs in raw.items():
        if isinstance(attrs, dict):
            slack_id = attrs.get("slack_id", "")
            if not slack_id:
                raise ConfigError(
                    f"nudge.user_mapping.{github_login}.slack_id is required"
                )
            mappings.append(
                UserMapping(
                    github_login=github_login,
                    slack_id=slack_id,
                    timezone=attrs.get("timezone", "UTC"),
                )
            )
    return mappings


def _parse_monitor(raw: dict[str, Any]) -> MonitorConfig:
    mode = _get(raw, "mode", str, "polling")
    if mode not in ("polling", "webhook"):
        raise ConfigError(
            f"monitor.mode must be 'polling' or 'webhook', got '{mode}'"
        )
    return MonitorConfig(
        mode=mode,
        poll_interval=_get(raw, "poll_interval", int, 300),
        active_hours=_get(raw, "active_hours", str, "22:00-09:00"),
    )


def _parse_auto_fix(raw: dict[str, Any]) -> AutoFixConfig:
    return AutoFixConfig(
        enabled=_get(raw, "enabled", bool, True),
        run_tests=_get(raw, "run_tests", bool, True),
        max_retries=_get(raw, "max_retries", int, 3),
        commit_prefix=_get(raw, "commit_prefix", str, "fix(review):"),
    )


def _parse_bot_reviewers(raw: dict[str, Any]) -> BotReviewersConfig:
    known_bots_raw = raw.get("known_bots", {})
    known_bots = _parse_known_bots(known_bots_raw) if known_bots_raw else []
    return BotReviewersConfig(
        enabled=_get(raw, "enabled", bool, True),
        max_rounds_per_bot=_get(raw, "max_rounds_per_bot", int, 3),
        auto_resolve=_get(raw, "auto_resolve", bool, True),
        handle_false_positives=_get(raw, "handle_false_positives", bool, True),
        known_bots=known_bots,
    )


def _parse_auto_merge(raw: dict[str, Any]) -> AutoMergeConfig:
    merge_method = _get(raw, "merge_method", str, "squash")
    if merge_method not in ("squash", "merge", "rebase"):
        raise ConfigError(
            f"auto_merge.merge_method must be 'squash', 'merge', or 'rebase', "
            f"got '{merge_method}'"
        )
    return AutoMergeConfig(
        enabled=_get(raw, "enabled", bool, False),
        required_approvals=_get(raw, "required_approvals", int, 1),
        wait_for_ci=_get(raw, "wait_for_ci", bool, True),
        merge_method=merge_method,
    )


def _parse_notification(raw: dict[str, Any]) -> NotificationConfig:
    return NotificationConfig(
        channels=_get(raw, "channels", list, ["slack"]),
        slack_webhook=_get(raw, "slack_webhook", str, ""),
        slack_bot_token=_get(raw, "slack_bot_token", str, ""),
    )


def _parse_digest(raw: dict[str, Any]) -> DigestConfig:
    return DigestConfig(
        enabled=_get(raw, "enabled", bool, False),
        send_time=_get(raw, "send_time", str, "09:00"),
        timezone=_get(raw, "timezone", str, "Asia/Shanghai"),
        channel=_get(raw, "channel", str, "email"),
        email_to=_get(raw, "email_to", str, ""),
        email_from=_get(raw, "email_from", str, ""),
        smtp_host=_get(raw, "smtp_host", str, ""),
        smtp_port=_get(raw, "smtp_port", int, 587),
    )


def _parse_nudge(raw: dict[str, Any]) -> NudgeConfig:
    user_mapping_raw = raw.get("user_mapping", {})
    user_mapping = _parse_user_mapping(user_mapping_raw) if user_mapping_raw else []
    return NudgeConfig(
        enabled=_get(raw, "enabled", bool, False),
        wait_before_nudge=_get(raw, "wait_before_nudge", int, 14400),
        nudge_interval=_get(raw, "nudge_interval", int, 28800),
        max_nudges_per_reviewer=_get(raw, "max_nudges_per_reviewer", int, 3),
        respect_working_hours=_get(raw, "respect_working_hours", bool, True),
        default_working_hours=_get(raw, "default_working_hours", str, "09:00-18:00"),
        message_template=_get(
            raw,
            "message_template",
            str,
            NudgeConfig.message_template,
        ),
        user_mapping=user_mapping,
    )


def _parse_safety(raw: dict[str, Any]) -> SafetyConfig:
    return SafetyConfig(
        max_files_changed=_get(raw, "max_files_changed", int, 10),
        max_lines_changed=_get(raw, "max_lines_changed", int, 200),
        require_test_pass=_get(raw, "require_test_pass", bool, True),
        blocked_paths=_get(raw, "blocked_paths", list, []),
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_config(path: str | None = None) -> Config:
    """Load and validate the AI-PR configuration file.

    Parameters
    ----------
    path:
        Explicit path to a TOML configuration file.  When *None*, the path
        is determined by the ``AI_PR_CONFIG`` environment variable, falling
        back to ``~/.ai-pr/ai-pr.toml``.

    Returns
    -------
    Config
        A fully-parsed configuration object.

    Raises
    ------
    ConfigError
        If the file does not exist, cannot be parsed, or contains invalid
        values.
    """
    config_path = _resolve_config_path(path)

    if not config_path.exists():
        raise ConfigError(f"Configuration file not found: {config_path}")

    try:
        with open(config_path, "rb") as fh:
            raw = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Failed to parse TOML configuration: {exc}") from exc

    # -- repos (required) ---------------------------------------------------
    raw_repos = raw.get("repos", [])
    if not isinstance(raw_repos, list):
        raise ConfigError("'repos' must be a TOML array of tables ([[repos]])")
    if not raw_repos:
        raise ConfigError(
            "At least one [[repos]] entry is required in the configuration"
        )
    repos = _parse_repos(raw_repos)

    # -- sections (all optional, fall back to defaults) ---------------------
    github = GithubConfig()
    monitor = _parse_monitor(raw.get("monitor", {}))
    auto_fix = _parse_auto_fix(raw.get("auto_fix", {}))
    bot_reviewers = _parse_bot_reviewers(raw.get("bot_reviewers", {}))
    auto_merge = _parse_auto_merge(raw.get("auto_merge", {}))
    notification = _parse_notification(raw.get("notification", {}))
    digest = _parse_digest(raw.get("digest", {}))
    nudge = _parse_nudge(raw.get("nudge", {}))
    safety = _parse_safety(raw.get("safety", {}))

    return Config(
        github=github,
        repos=repos,
        monitor=monitor,
        auto_fix=auto_fix,
        bot_reviewers=bot_reviewers,
        auto_merge=auto_merge,
        notification=notification,
        digest=digest,
        nudge=nudge,
        safety=safety,
    )
