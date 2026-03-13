"""Daily Digest email generation and delivery for AI-PR."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import structlog

from ai_pr.notify.email import EmailSender

logger = structlog.get_logger()


class DigestEngine:
    """Generate and send Daily Digest emails summarising monitored PRs.

    Parameters
    ----------
    db:
        Database instance (``ai_pr.db.Database``).  Typed as ``Any``
        to avoid circular imports.
    email_sender:
        Pre-configured :class:`EmailSender` used for delivery.
    config:
        Top-level :class:`Config` object (typed as ``Any`` to avoid
        circular imports).
    """

    def __init__(
        self,
        db: Any,
        email_sender: EmailSender,
        config: Any,
    ) -> None:
        self.db = db
        self.email_sender = email_sender
        self.config = config

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def generate_and_send(self) -> bool:
        """Generate the daily digest and send it by email.

        Returns ``True`` if the email was sent successfully.
        """
        prs = self.db.get_all_open_prs()
        digest = self._categorize_prs(prs)
        html = self._render_html(digest)
        subject = self._build_subject(digest["summary"])

        email_to = self.config.digest.email_to
        if not email_to:
            logger.warning("digest_skipped", reason="no email_to configured")
            return False

        success = await self.email_sender.send(
            to=email_to,
            subject=subject,
            html_body=html,
        )

        if success:
            logger.info(
                "digest_sent",
                to=email_to,
                summary=digest["summary"],
            )
        return success

    # ------------------------------------------------------------------
    # PR categorisation
    # ------------------------------------------------------------------

    def _categorize_prs(self, prs: list[dict[str, Any]]) -> dict[str, Any]:
        """Classify PRs into digest sections.

        Categories
        ----------
        * **ready_to_merge** -- approved with CI passing
        * **ai_fixed** -- AI auto-fixed, awaiting re-review
        * **needs_human** -- contains escalated comments
        * **waiting_review** -- still waiting for reviewer action
        """
        result: dict[str, Any] = {
            "ready_to_merge": [],
            "ai_fixed": [],
            "needs_human": [],
            "waiting_review": [],
            "summary": {},
        }

        for pr in prs:
            pr_id = pr["id"]
            comments = self.db.get_comments_for_pr(pr_id)

            escalated = [
                c for c in comments if c.get("status") == "escalated"
            ]
            fixed = [c for c in comments if c.get("status") == "fixed"]

            status = pr.get("status", "open")

            # A PR is "ready to merge" if its status has been set to
            # "approved" by the monitor (simplified; the full check
            # would query the GitHub API for approvals + CI).
            if status == "approved":
                result["ready_to_merge"].append({"pr": pr})
            elif escalated:
                result["needs_human"].append(
                    {"pr": pr, "escalated_comments": escalated}
                )
            elif fixed:
                result["ai_fixed"].append(
                    {"pr": pr, "fixed_comments": fixed}
                )
            else:
                nudge_records = self.db.get_nudge_records_for_pr(pr_id)
                result["waiting_review"].append(
                    {"pr": pr, "nudge_records": nudge_records}
                )

        result["summary"] = {
            "total": len(prs),
            "ready_to_merge": len(result["ready_to_merge"]),
            "ai_fixed": len(result["ai_fixed"]),
            "needs_human": len(result["needs_human"]),
            "waiting_review": len(result["waiting_review"]),
        }

        return result

    # ------------------------------------------------------------------
    # HTML rendering
    # ------------------------------------------------------------------

    def _render_html(self, digest: dict[str, Any]) -> str:
        """Render the full HTML email body for the digest.

        The email contains four sections plus a summary footer:

        1. Ready to Merge
        2. AI Auto-fixed (awaiting re-review)
        3. Needs Human Attention
        4. Waiting for Review
        5. Summary statistics
        """
        date_str = datetime.now().strftime("%m月%d日")
        s = digest["summary"]

        html = f"""\
<html><body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, monospace; padding: 20px; color: #1a1a1a;">
<h2 style="border-bottom: 2px solid #e5e7eb; padding-bottom: 8px;">AI-PR Daily Digest &mdash; {date_str}</h2>
"""

        # -- Ready to Merge ------------------------------------------------
        if digest["ready_to_merge"]:
            html += '<h3 style="color: #22c55e;">&#x2705; 可以 Merge</h3>'
            for item in digest["ready_to_merge"]:
                pr = item["pr"]
                approvers = ", ".join(
                    f"@{a}" for a in item.get("approvers", [])
                )
                approver_line = (
                    f"Approved by: {approvers}<br>" if approvers else ""
                )
                html += (
                    '<div style="margin: 10px 0; padding: 10px; '
                    'background: #f0fdf4; border-radius: 4px;">'
                    f'<strong>#{pr["pr_number"]}</strong> - {pr["pr_title"]}<br>'
                    f"{approver_line}"
                    f'<a href="{pr["pr_url"]}">&rarr; 点击查看</a>'
                    "</div>"
                )

        # -- AI Fixed ------------------------------------------------------
        if digest["ai_fixed"]:
            html += (
                '<h3 style="color: #3b82f6;">'
                "&#x1F527; AI 已自动修复（等待 Re-review）</h3>"
            )
            for item in digest["ai_fixed"]:
                pr = item["pr"]
                fixed_count = len(item.get("fixed_comments", []))
                html += (
                    '<div style="margin: 10px 0; padding: 10px; '
                    'background: #eff6ff; border-radius: 4px;">'
                    f'<strong>#{pr["pr_number"]}</strong> - {pr["pr_title"]}<br>'
                    f"已处理 {fixed_count} 条 comments<br>"
                    f'<a href="{pr["pr_url"]}">&rarr; 点击查看</a>'
                    "</div>"
                )

        # -- Needs Human ---------------------------------------------------
        if digest["needs_human"]:
            html += (
                '<h3 style="color: #f59e0b;">'
                "&#x26A0;&#xFE0F; 需要你人工处理</h3>"
            )
            for item in digest["needs_human"]:
                pr = item["pr"]
                esc_count = len(item.get("escalated_comments", []))
                html += (
                    '<div style="margin: 10px 0; padding: 10px; '
                    'background: #fffbeb; border-radius: 4px;">'
                    f'<strong>#{pr["pr_number"]}</strong> - {pr["pr_title"]}<br>'
                    f"{esc_count} 条 comment 需要你处理<br>"
                    f'<a href="{pr["pr_url"]}">&rarr; 点击查看</a>'
                    "</div>"
                )

        # -- Waiting Review ------------------------------------------------
        if digest["waiting_review"]:
            html += '<h3 style="color: #6b7280;">&#x23F3; 等待 Review</h3>'
            for item in digest["waiting_review"]:
                pr = item["pr"]
                nudge_records = item.get("nudge_records", [])
                if nudge_records:
                    nudge_info = ", ".join(
                        f'@{n["reviewer_login"]} (已催{n["nudge_count"]}次)'
                        for n in nudge_records
                    )
                else:
                    nudge_info = "尚未催促"
                html += (
                    '<div style="margin: 10px 0; padding: 10px; '
                    'background: #f9fafb; border-radius: 4px;">'
                    f'<strong>#{pr["pr_number"]}</strong> - {pr["pr_title"]}<br>'
                    f"催促情况: {nudge_info}<br>"
                    f'<a href="{pr["pr_url"]}">&rarr; 点击查看</a>'
                    "</div>"
                )

        # -- Summary -------------------------------------------------------
        html += f"""\
<hr style="border: none; border-top: 1px solid #e5e7eb; margin: 20px 0;">
<p><strong>&#x1F4CA; 汇总:</strong> \
监控中 {s['total']} 个 PR | \
可 merge {s['ready_to_merge']} | \
AI 已修复 {s['ai_fixed']} | \
需人工 {s['needs_human']} | \
等待 review {s['waiting_review']}</p>
</body></html>"""

        return html

    # ------------------------------------------------------------------
    # Subject line
    # ------------------------------------------------------------------

    def _build_subject(self, summary: dict[str, int]) -> str:
        """Build the digest email subject line.

        Example output::

            [AI-PR Daily Digest] 3月13日 -- 2个PR需关注, 1个可merge
        """
        date_str = datetime.now().strftime("%-m月%-d日")
        parts: list[str] = []
        if summary.get("needs_human"):
            parts.append(f"{summary['needs_human']}个PR需关注")
        if summary.get("ready_to_merge"):
            parts.append(f"{summary['ready_to_merge']}个可merge")

        detail = ", ".join(parts) if parts else "一切正常"
        return f"[AI-PR Daily Digest] {date_str} — {detail}"
