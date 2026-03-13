"""AI-PR core data models."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class PRStatus(Enum):
    """PR lifecycle status."""

    OPEN = "open"
    APPROVED = "approved"
    MERGED = "merged"
    CLOSED = "closed"


class CommentAuthorType(Enum):
    """Whether a review comment was left by a human or a bot."""

    HUMAN = "human"
    BOT = "bot"


class CommentClassification(Enum):
    """AI-determined actionability of a review comment."""

    FIXABLE = "fixable"                  # Can be auto-fixed
    NEEDS_HUMAN = "needs_human"          # Requires human judgment
    FALSE_POSITIVE = "false_positive"    # Bot suggestion is incorrect
    NOT_APPLICABLE = "not_applicable"    # Valid in general but does not apply here
    INFORMATIONAL = "informational"      # Informational only, no action needed


class CommentStatus(Enum):
    """Processing status of a review comment."""

    PENDING = "pending"
    PROCESSING = "processing"
    FIXED = "fixed"
    RESOLVED = "resolved"
    ESCALATED = "escalated"
    SKIPPED = "skipped"
    FAILED = "failed"


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclass
class RepoConfig:
    """Configuration for a single monitored repository."""

    name: str              # "owner/repo" format
    local_path: Path       # Local clone directory
    gh_account: str        # gh auth account name (e.g. "chaoqunzhao_microsoft")
    test_command: str = ""  # Test command for this repo

    @property
    def owner(self) -> str:
        return self.name.split("/")[0]

    @property
    def repo(self) -> str:
        return self.name.split("/")[1]


@dataclass
class PRInfo:
    """Runtime representation of a monitored pull request."""

    repo_owner: str
    repo_name: str
    pr_number: int
    pr_url: str
    pr_title: str
    branch_name: str
    author: str
    status: PRStatus = PRStatus.OPEN
    requested_reviewers: list[str] = field(default_factory=list)
    submitted_reviews: dict[str, str] = field(default_factory=dict)  # login -> state


@dataclass
class ReviewComment:
    """A single review comment associated with a PR."""

    comment_id: int
    review_id: int | None
    thread_id: str | None
    author: str
    author_type: CommentAuthorType
    bot_name: str | None
    body: str
    file_path: str | None
    line_number: int | None
    diff_hunk: str | None
    classification: CommentClassification | None = None
    status: CommentStatus = CommentStatus.PENDING


@dataclass
class FixResult:
    """Outcome of an auto-fix attempt."""

    success: bool
    commit_sha: str | None = None
    files_changed: list[str] = field(default_factory=list)
    lines_changed: int = 0
    reply_body: str = ""
    error: str | None = None


@dataclass
class NudgeTarget:
    """A reviewer who may need a nudge reminder."""

    github_login: str
    slack_user_id: str
    display_name: str
    timezone: str
    nudge_count: int = 0
    last_nudged_at: datetime | None = None


# ---------------------------------------------------------------------------
# Event classes (consumed by EventDispatcher)
# ---------------------------------------------------------------------------


@dataclass
class NewCommentEvent:
    """Emitted when a new review comment is detected on a monitored PR."""

    pr_id: int
    comment: ReviewComment


@dataclass
class NudgeNeededEvent:
    """Emitted when one or more reviewers have not yet responded."""

    pr_id: int
    reviewers: list[str]


@dataclass
class NewApprovalEvent:
    """Emitted when a new approval is detected on a monitored PR."""

    pr_id: int
    approvers: set[str]


@dataclass
class PRStatusChangedEvent:
    """Emitted when the PR status transitions (e.g. open -> merged)."""

    pr_id: int
    new_status: PRStatus
