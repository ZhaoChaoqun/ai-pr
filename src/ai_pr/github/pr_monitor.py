"""PR status monitor.

Polls GitHub for state changes on watched pull requests and emits
event dicts consumed by :class:`~ai_pr.core.dispatcher.EventDispatcher`.
"""

from __future__ import annotations

from datetime import datetime, timezone

import structlog

logger = structlog.get_logger()


class PRMonitor:
    """PR status monitor."""

    def __init__(self, gh_client, db, config) -> None:
        """
        Parameters
        ----------
        gh_client:
            :class:`~ai_pr.github.client.GitHubClient` instance.
        db:
            :class:`~ai_pr.db.Database` instance.
        config:
            Configuration dict (converted from :class:`~ai_pr.config.Config`).
        """
        self.gh = gh_client
        self.db = db
        self.config = config

    async def check_pr(self, pr_id: int) -> list[dict]:
        """Check a single PR for state changes and return pending events.

        Each event is a plain dict with at least ``{"type": str, "pr_id": int}``.

        Supported event types:

        * ``"new_comment"`` -- a review comment we haven't seen before.
        * ``"nudge_needed"`` -- reviewers who have not yet responded.
        * ``"new_approval"`` -- one or more approvals detected.
        * ``"status_changed"`` -- the PR transitioned (e.g. open -> merged).
        """
        pr = self.db.get_pr(pr_id)
        if not pr:
            return []

        events: list[dict] = []
        owner, repo = pr["repo_owner"], pr["repo_name"]
        pr_number = pr["pr_number"]

        # 1. Check whether the PR has been merged / closed.
        gh_pr = await self.gh.get_pull_request(owner, repo, pr_number)
        new_status = "merged" if gh_pr.get("merged") else gh_pr.get("state", "open")
        if new_status != pr["status"]:
            events.append({
                "type": "status_changed",
                "pr_id": pr_id,
                "new_status": new_status,
            })

        # 2. Fetch new review comments (incremental via ``since``).
        last_check = pr.get("updated_at")
        new_comments = await self.gh.get_review_comments(
            owner, repo, pr_number, since=last_check,
        )
        for comment in new_comments:
            cid = comment["id"]
            if not self.db.comment_exists(pr_id, cid):
                events.append({
                    "type": "new_comment",
                    "pr_id": pr_id,
                    "comment": {
                        "comment_id": cid,
                        "review_id": comment.get("pull_request_review_id"),
                        "thread_id": comment.get("node_id"),
                        "author": comment["user"]["login"],
                        "user_type": comment["user"].get("type", "User"),
                        "body": comment["body"],
                        "file_path": comment.get("path"),
                        "line_number": comment.get("line") or comment.get("original_line"),
                        "diff_hunk": comment.get("diff_hunk"),
                    },
                })

        # 3. Check review state -- detect new approvals.
        reviews = await self.gh.get_reviews(owner, repo, pr_number)
        current_approvals = {
            r["user"]["login"] for r in reviews if r["state"] == "APPROVED"
        }
        if current_approvals and pr["status"] == "open":
            events.append({
                "type": "new_approval",
                "pr_id": pr_id,
                "approvers": list(current_approvals),
            })

        # 4. Check whether we should nudge pending reviewers.
        if self._should_nudge(pr):
            requested = await self.gh.get_requested_reviewers(owner, repo, pr_number)
            requested_logins = [r["login"] for r in requested.get("users", [])]
            reviewed_logins = {r["user"]["login"] for r in reviews}
            pending = [r for r in requested_logins if r not in reviewed_logins]
            if pending:
                events.append({
                    "type": "nudge_needed",
                    "pr_id": pr_id,
                    "reviewers": pending,
                })

        # Update the last-check timestamp.
        self.db.update_last_check_time(pr_id)
        return events

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _should_nudge(self, pr: dict) -> bool:
        """Return ``True`` when enough time has elapsed to nudge reviewers."""
        created = pr.get("created_at", "")
        if not created:
            return False
        try:
            created_dt = datetime.fromisoformat(created)
            age_seconds = (datetime.now(timezone.utc) - created_dt).total_seconds()
            return age_seconds >= self.config.nudge.wait_before_nudge
        except (ValueError, TypeError):
            return False
