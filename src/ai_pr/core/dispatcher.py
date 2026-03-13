"""Event dispatcher -- the central orchestration layer for AI-PR.

Consumes events produced by :class:`~ai_pr.github.pr_monitor.PRMonitor`
and delegates to the appropriate subsystems (router, Claude Code executor,
git manager, merge engine, nudge engine, notification service).
"""

from __future__ import annotations

import structlog

logger = structlog.get_logger()


class EventDispatcher:
    """Event dispatcher -- system core scheduling."""

    def __init__(
        self,
        pr_monitor,
        router,
        claude_executor,
        git_manager,
        gh_client,
        nudge_engine,
        merge_engine,
        notification_service,
        db,
        config,
    ) -> None:
        self.pr_monitor = pr_monitor
        self.router = router
        self.claude_executor = claude_executor
        self.git_manager = git_manager
        self.gh = gh_client
        self.nudge_engine = nudge_engine
        self.merge_engine = merge_engine
        self.notification_service = notification_service
        self.db = db
        self.config = config

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    async def process_pr(self, pr_id: int) -> None:
        """Process the complete event cycle for a single PR."""
        events = await self.pr_monitor.check_pr(pr_id)

        for event in events:
            event_type = event["type"]

            if event_type == "new_comment":
                await self._handle_new_comment(event)
            elif event_type == "nudge_needed":
                await self.nudge_engine.nudge_pending_reviewers(
                    event["pr_id"], event["reviewers"],
                )
            elif event_type == "new_approval":
                await self._check_merge_ready(event["pr_id"])
            elif event_type == "status_changed":
                self.db.update_pr_status(event["pr_id"], event["new_status"])

    # ------------------------------------------------------------------
    # Comment handling
    # ------------------------------------------------------------------

    async def _handle_new_comment(self, event: dict) -> None:
        """Handle a new review comment end-to-end.

        1. Persist the comment to the database.
        2. Route to the appropriate handler and obtain a classification.
        3. If *fixable*: invoke Claude Code, run tests, safety-check, commit,
           push, reply to the comment, and resolve the thread.
        4. If *needs_human*: mark as escalated and send a notification.
        5. Other classifications (false_positive, not_applicable,
           informational) are handled by the router/handler directly.
        """
        pr_id = event["pr_id"]
        comment = event["comment"]
        pr = self.db.get_pr(pr_id)

        # Persist the comment.
        author_type = "bot" if comment.get("user_type") == "Bot" else "human"
        bot_name = comment["author"] if author_type == "bot" else None
        self.db.save_comment(
            pr_id,
            comment_id=comment["comment_id"],
            review_id=comment.get("review_id"),
            thread_id=comment.get("thread_id"),
            author=comment["author"],
            author_type=author_type,
            bot_name=bot_name,
            body=comment["body"],
            file_path=comment.get("file_path"),
            line_number=comment.get("line_number"),
            diff_hunk=comment.get("diff_hunk"),
        )

        # Route and classify.
        result = await self.router.route(pr_id, comment)
        if result is None:
            return

        classification = result.get("classification", "")

        if classification == "fixable":
            await self._execute_fix(pr_id, pr, comment, result)
        elif classification in ("needs_human", ""):
            self.db.update_comment_status(
                pr_id, comment["comment_id"], "escalated",
            )
            self.db.log_audit(pr_id, "escalated", {
                "comment_id": comment["comment_id"],
                "reason": result.get("reason", ""),
            })
        # false_positive / not_applicable / informational are already
        # handled by the router/handler -- nothing more to do here.

    # ------------------------------------------------------------------
    # Fix execution
    # ------------------------------------------------------------------

    async def _execute_fix(
        self,
        pr_id: int,
        pr: dict,
        comment: dict,
        classify_result: dict,
    ) -> None:
        """Execute the full fix pipeline for a *fixable* comment."""
        # 1. Look up repo configuration.
        repo_key = f"{pr['repo_owner']}/{pr['repo_name']}"
        repo_config = self._get_repo_config(repo_key)

        # 2. Ensure the local repo is on the correct branch.
        repo_dir = await self.git_manager.ensure_repo(
            repo_config.local_path,
            pr["branch_name"],
            repo_config.gh_account,
        )

        # 3. Invoke Claude Code to apply the fix.
        fix_result = await self.claude_executor.fix_comment(
            repo_dir=repo_dir,
            comment_author=comment["author"],
            comment_author_type=comment.get("author_type", "human"),
            comment_body=comment["body"],
            file_path=comment.get("file_path"),
            line_number=comment.get("line_number"),
            diff_hunk=comment.get("diff_hunk"),
            pr_title=pr["pr_title"],
            pr_number=pr["pr_number"],
            repo_full_name=repo_key,
        )

        if not fix_result["success"]:
            self.db.update_comment_status(
                pr_id, comment["comment_id"], "failed",
            )
            self.db.log_audit(pr_id, "fix_failed", {
                "comment_id": comment["comment_id"],
                "error": fix_result.get("error"),
            })
            return

        # 4. Safety checks (file count, line count, blocked paths).
        safety_cfg = self.config.safety
        changed_files = await self.git_manager.get_changed_files(repo_dir)
        changed_lines = await self.git_manager.count_changed_lines(repo_dir)

        max_files = safety_cfg.max_files_changed
        max_lines = safety_cfg.max_lines_changed
        blocked_paths = safety_cfg.blocked_paths

        if len(changed_files) > max_files:
            logger.warning("safety_too_many_files", count=len(changed_files))
            await self.git_manager.reset_changes(repo_dir)
            self.db.update_comment_status(pr_id, comment["comment_id"], "failed")
            self.db.log_audit(pr_id, "safety_blocked", {
                "comment_id": comment["comment_id"],
                "reason": f"Too many files changed: {len(changed_files)}/{max_files}",
            })
            return

        if changed_lines > max_lines:
            logger.warning("safety_too_many_lines", count=changed_lines)
            await self.git_manager.reset_changes(repo_dir)
            self.db.update_comment_status(pr_id, comment["comment_id"], "failed")
            self.db.log_audit(pr_id, "safety_blocked", {
                "comment_id": comment["comment_id"],
                "reason": f"Too many lines changed: {changed_lines}/{max_lines}",
            })
            return

        for fpath in changed_files:
            for blocked in blocked_paths:
                if fpath.startswith(blocked):
                    logger.warning("safety_blocked_path", file=fpath, pattern=blocked)
                    await self.git_manager.reset_changes(repo_dir)
                    self.db.update_comment_status(pr_id, comment["comment_id"], "failed")
                    self.db.log_audit(pr_id, "safety_blocked", {
                        "comment_id": comment["comment_id"],
                        "reason": f"Blocked path: {fpath}",
                    })
                    return

        # 5. Run tests (if configured).
        auto_fix_cfg = self.config.auto_fix
        test_command = repo_config.test_command
        if auto_fix_cfg.run_tests and test_command:
            from ai_pr.fixer.test_runner import TestRunner

            runner = TestRunner()
            passed, test_output = await runner.run_tests(repo_dir, test_command)
            if not passed:
                logger.warning("test_failed_after_fix", output=test_output[:500])
                await self.git_manager.reset_changes(repo_dir)
                self.db.update_comment_status(pr_id, comment["comment_id"], "failed")
                self.db.log_audit(pr_id, "test_failed", {
                    "comment_id": comment["comment_id"],
                    "test_output": test_output[:1000],
                })
                return

        # 6. Commit and push.
        commit_prefix = auto_fix_cfg.commit_prefix
        commit_message = f"{commit_prefix} address review comment by {comment['author']}"
        sha = await self.git_manager.commit_and_push(
            repo_dir, commit_message, pr["branch_name"],
        )

        # 7. Reply to the review comment on GitHub.
        owner, repo_name = pr["repo_owner"], pr["repo_name"]
        reply_body = (
            f"Fixed in {sha[:7]}. "
            f"Changes applied automatically based on your feedback."
        )
        try:
            await self.gh.reply_to_comment(
                owner, repo_name, pr["pr_number"],
                comment["comment_id"], reply_body,
            )
        except Exception as exc:
            logger.error("reply_failed", error=str(exc))

        # 8. Resolve the review thread (if thread_id is available).
        thread_id = comment.get("thread_id")
        if thread_id:
            try:
                await self.gh.resolve_thread(owner, repo_name, thread_id)
            except Exception as exc:
                logger.error("resolve_thread_failed", error=str(exc))

        # 9. Update status and audit log.
        self.db.update_comment_status(
            pr_id,
            comment["comment_id"],
            "fixed",
            fix_commit_sha=sha,
            reply_body=reply_body,
        )
        self.db.log_audit(pr_id, "fix_applied", {
            "comment_id": comment["comment_id"],
            "commit_sha": sha,
            "files_changed": changed_files,
            "lines_changed": changed_lines,
        })
        logger.info(
            "fix_applied",
            pr_id=pr_id,
            comment_id=comment["comment_id"],
            commit_sha=sha,
        )

    # ------------------------------------------------------------------
    # Merge readiness
    # ------------------------------------------------------------------

    async def _check_merge_ready(self, pr_id: int) -> None:
        """Check whether the PR satisfies auto-merge conditions."""
        if not self.config.auto_merge.enabled:
            return
        await self.merge_engine.try_merge(pr_id)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_repo_config(self, repo_key: str):
        """Look up the per-repo configuration for *repo_key* (``owner/repo``).

        Falls back to a minimal object so that callers always receive a usable
        result.
        """
        for r in self.config.repos:
            if r.name == repo_key:
                return r
        # Fallback -- callers should still work (with empty test_command etc.)
        from ai_pr.models import RepoConfig
        from pathlib import Path
        return RepoConfig(name=repo_key, local_path=Path(""), gh_account="", test_command="")
