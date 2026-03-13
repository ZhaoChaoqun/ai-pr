"""Human comment 处理器。

处理来自人类 reviewer 的 review comment，
使用 AI 分类并决定是否可以自动修复。
"""

from __future__ import annotations

import structlog

from ai_pr.processor.classifier import CommentClassifier

logger = structlog.get_logger()


class HumanHandler:
    """Human Comment 处理器"""

    def __init__(self, claude_executor, db, config):
        self.claude = claude_executor  # ClaudeCodeExecutor
        self.db = db                   # Database
        self.config = config           # AutoFixConfig

    async def handle(self, pr_id: int, comment: dict) -> dict | None:
        """处理 human comment

        1. 使用 Claude 分类（fixable vs needs_human）
        2. 检查修复尝试次数
        3. 可修复则返回 fixable 标记，需人工则返回 escalated 标记

        返回 {"success": bool, "classification": str, "action": str, "error": str | None}
        """
        comment_id = comment["comment_id"]
        body = comment.get("body", "")

        logger.info(
            "human_handler.start",
            pr_id=pr_id,
            comment_id=comment_id,
            author=comment.get("author"),
        )

        # 1. 快速预分类
        classification = CommentClassifier.quick_classify(body)

        if classification is None:
            # 需要 AI 判断
            try:
                classification = await self._ai_classify(pr_id, comment)
            except Exception as exc:
                logger.error(
                    "human_handler.classify_error",
                    pr_id=pr_id,
                    comment_id=comment_id,
                    error=str(exc),
                )
                return {
                    "success": False,
                    "classification": "unknown",
                    "action": "classify_failed",
                    "error": str(exc),
                }

        # 持久化分类结果
        self.db.update_comment_classification(pr_id, comment_id, classification)
        logger.info(
            "human_handler.classified",
            pr_id=pr_id,
            comment_id=comment_id,
            classification=classification,
        )

        # 2. 根据分类决定动作
        if classification == "fixable":
            return await self._handle_fixable(pr_id, comment)
        elif classification == "needs_human":
            return self._handle_needs_human(pr_id, comment, classification)
        else:
            # informational / not_applicable 等
            return {
                "success": True,
                "classification": classification,
                "action": "skipped",
                "error": None,
            }

    async def _handle_fixable(self, pr_id: int, comment: dict) -> dict:
        """处理可自动修复的 comment"""
        comment_id = comment["comment_id"]
        max_retries = getattr(self.config, "max_retries", 3)

        # 检查修复尝试次数
        comments = self.db.get_comments_for_pr(pr_id)
        existing = next(
            (c for c in comments if c["comment_id"] == comment_id), None
        )
        attempt_count = existing["attempt_count"] if existing else 0

        if attempt_count >= max_retries:
            logger.warning(
                "human_handler.max_retries_exceeded",
                pr_id=pr_id,
                comment_id=comment_id,
                attempt_count=attempt_count,
            )
            self.db.update_comment_status(pr_id, comment_id, "escalated")
            self.db.log_audit(pr_id, "human_comment_max_retries", {
                "comment_id": comment_id,
                "attempt_count": attempt_count,
            })
            return {
                "success": False,
                "classification": "fixable",
                "action": "escalated_max_retries",
                "error": f"Max retries ({max_retries}) exceeded for comment {comment_id}",
            }

        # 标记为可修复，增加尝试计数
        self.db.increment_attempt_count(pr_id, comment_id)
        logger.info(
            "human_handler.fixable",
            pr_id=pr_id,
            comment_id=comment_id,
            attempt=attempt_count + 1,
        )

        return {
            "success": True,
            "classification": "fixable",
            "action": "fixable",
            "error": None,
        }

    def _handle_needs_human(self, pr_id: int, comment: dict, classification: str) -> dict:
        """处理需要人工介入的 comment"""
        comment_id = comment["comment_id"]

        self.db.update_comment_status(pr_id, comment_id, "escalated")
        self.db.log_audit(pr_id, "human_comment_escalated", {
            "comment_id": comment_id,
            "classification": classification,
            "author": comment.get("author"),
        })

        logger.info(
            "human_handler.escalated",
            pr_id=pr_id,
            comment_id=comment_id,
        )

        return {
            "success": True,
            "classification": classification,
            "action": "escalated",
            "error": None,
        }

    async def _ai_classify(self, pr_id: int, comment: dict) -> str:
        """使用 Claude 对 human comment 进行分类"""
        prompt = (
            "Classify the following human code review comment into one of these categories:\n"
            "- fixable: The reviewer requests a specific, concrete code change that can be "
            "automated (e.g. rename variable, fix typo, add import, adjust formatting).\n"
            "- needs_human: The comment involves design decisions, architectural concerns, "
            "or requires discussion before any code change.\n"
            "\n"
            f"File: {comment.get('file_path', 'N/A')}\n"
            f"Line: {comment.get('line_number', 'N/A')}\n"
            f"Diff hunk:\n{comment.get('diff_hunk', 'N/A')}\n"
            f"\nComment body:\n{comment.get('body', '')}\n"
            "\nRespond with ONLY the category name (e.g. 'fixable')."
        )
        result = await self.claude.run(prompt, read_only=True)
        response = result.strip().lower().strip("'\"")

        if response in {"fixable", "needs_human"}:
            return response
        # 尝试从响应中提取
        if "fixable" in response:
            return "fixable"
        if "needs_human" in response:
            return "needs_human"

        logger.warning(
            "human_handler.ai_classify_unexpected",
            pr_id=pr_id,
            response=response,
        )
        # 默认保守处理，escalate 给人类
        return "needs_human"
