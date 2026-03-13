"""Automatic merge engine for AI-PR.

Checks pre-conditions (approvals, CI, unresolved threads) and merges
a pull request when all requirements are satisfied.
"""

from __future__ import annotations

import structlog

logger = structlog.get_logger()


class MergeEngine:
    """Automatic merge engine."""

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
            Uses the ``auto_merge`` section for merge options.
        """
        self.gh = gh_client
        self.db = db
        self.config = config

    async def try_merge(self, pr_id: int) -> dict:
        """Attempt to automatically merge a PR.

        Returns
        -------
        dict
            ``{"merged": bool, "reason": str}``

        The merge is performed only when **all** of the following hold:

        1. ``auto_merge.enabled`` is ``True`` in the configuration.
        2. The number of approvals meets ``auto_merge.required_approvals``.
        3. All CI check-runs have concluded with ``success`` (when
           ``auto_merge.wait_for_ci`` is ``True``).
        4. There are no unresolved review comments (status ``pending``
           or ``processing``) in the local database.
        """
        merge_cfg = self.config.auto_merge

        # 1. Auto-merge must be enabled.
        if not merge_cfg.enabled:
            return {"merged": False, "reason": "auto_merge is disabled"}

        pr = self.db.get_pr(pr_id)
        if not pr:
            return {"merged": False, "reason": "PR not found in database"}

        if pr["status"] != "open":
            return {"merged": False, "reason": f"PR status is '{pr['status']}', not open"}

        owner, repo = pr["repo_owner"], pr["repo_name"]
        pr_number = pr["pr_number"]

        # 2. Check approval count.
        approved, approval_count = await self._check_approvals(owner, repo, pr_number)
        required = merge_cfg.required_approvals
        if not approved:
            return {
                "merged": False,
                "reason": f"Insufficient approvals: {approval_count}/{required}",
            }

        # 3. Check CI status.
        if merge_cfg.wait_for_ci:
            gh_pr = await self.gh.get_pull_request(owner, repo, pr_number)
            head_sha = gh_pr.get("head", {}).get("sha", "")
            if not head_sha:
                return {"merged": False, "reason": "Cannot determine HEAD SHA"}

            ci_passed, failed_checks = await self._check_ci(owner, repo, head_sha)
            if not ci_passed:
                return {
                    "merged": False,
                    "reason": f"CI checks not passed: {', '.join(failed_checks)}",
                }

        # 4. Check for unresolved review comments.
        comments = self.db.get_comments_for_pr(pr_id)
        unresolved = [
            c for c in comments
            if c.get("status") in ("pending", "processing")
        ]
        if unresolved:
            return {
                "merged": False,
                "reason": f"{len(unresolved)} unresolved comment(s) remaining",
            }

        # All conditions met -- merge.
        merge_method = merge_cfg.merge_method
        try:
            await self.gh.merge_pr(owner, repo, pr_number, method=merge_method)
        except Exception as exc:
            logger.error(
                "merge_failed",
                pr_id=pr_id,
                error=str(exc),
            )
            self.db.log_audit(pr_id, "merge_failed", {"error": str(exc)})
            return {"merged": False, "reason": f"Merge API call failed: {exc}"}

        # Record success.
        self.db.update_pr_status(pr_id, "merged")
        self.db.log_audit(pr_id, "merged", {
            "method": merge_method,
            "approvals": approval_count,
        })
        logger.info(
            "pr_merged",
            pr_id=pr_id,
            pr_number=pr_number,
            method=merge_method,
        )
        return {"merged": True, "reason": "All conditions met"}

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _check_approvals(
        self, owner: str, repo: str, pr_number: int,
    ) -> tuple[bool, int]:
        """Return ``(meets_requirement, count)`` for current approvals."""
        reviews = await self.gh.get_reviews(owner, repo, pr_number)
        approvals = {
            r["user"]["login"] for r in reviews if r["state"] == "APPROVED"
        }
        required = self.config.auto_merge.required_approvals
        return len(approvals) >= required, len(approvals)

    async def _check_ci(
        self, owner: str, repo: str, ref: str,
    ) -> tuple[bool, list[str]]:
        """Check CI status for *ref*.

        Returns ``(all_passed, failed_check_names)``.
        """
        check_runs = await self.gh.get_check_runs(owner, repo, ref)

        if not check_runs:
            # No check-runs registered -- treat as passing.
            return True, []

        failed: list[str] = []
        for run in check_runs:
            status = run.get("status", "")
            conclusion = run.get("conclusion", "")
            name = run.get("name", "unknown")

            if status != "completed":
                failed.append(f"{name} (in progress)")
            elif conclusion not in ("success", "skipped", "neutral"):
                failed.append(f"{name} ({conclusion})")

        return len(failed) == 0, failed
