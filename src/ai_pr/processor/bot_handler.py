"""Bot comment 处理器。

处理来自已知 bot reviewer（如 CodeRabbit、SonarQube 等）的 review comment，
包括分类、误报检测、自动修复和 resolve。
"""

from __future__ import annotations

import structlog

from ai_pr.processor.classifier import CommentClassifier

logger = structlog.get_logger()


class BotHandler:
    """Bot Comment 处理器"""

    def __init__(self, claude_executor, db, gh_client, config):
        self.claude = claude_executor  # ClaudeCodeExecutor
        self.db = db                   # Database
        self.gh = gh_client            # GitHubClient
        self.config = config           # BotReviewersConfig

    async def handle(self, pr_id: int, comment: dict) -> dict | None:
        """处理 bot comment

        1. 检查是否超过最大处理轮次
        2. 检查趋势是否发散
        3. 分类 comment（fixable/false_positive/informational/etc）
        4. 根据分类执行修复或 resolve

        返回 {"success": bool, "action": str, "error": str | None} 或 None
        """
        bot_name = comment.get("bot_name") or comment["author"]
        comment_id = comment["comment_id"]
        body = comment.get("body", "")

        logger.info(
            "bot_handler.start",
            pr_id=pr_id,
            comment_id=comment_id,
            bot_name=bot_name,
        )

        # 1. 检查是否超过最大处理轮次
        max_rounds = getattr(self.config, "max_rounds_per_bot", 3)
        round_count = self.db.get_bot_round_count(pr_id, bot_name)
        if round_count >= max_rounds:
            logger.warning(
                "bot_handler.max_rounds_exceeded",
                pr_id=pr_id,
                bot_name=bot_name,
                round_count=round_count,
                max_rounds=max_rounds,
            )
            self.db.log_audit(pr_id, "bot_max_rounds_exceeded", {
                "bot_name": bot_name,
                "round_count": round_count,
            })
            return {
                "success": False,
                "action": "skipped_max_rounds",
                "error": f"Max rounds ({max_rounds}) exceeded for {bot_name}",
            }

        # 2. 检查趋势是否发散
        if self._is_diverging(pr_id, bot_name):
            logger.warning(
                "bot_handler.diverging",
                pr_id=pr_id,
                bot_name=bot_name,
            )
            self.db.log_audit(pr_id, "bot_diverging_detected", {
                "bot_name": bot_name,
            })
            return {
                "success": False,
                "action": "skipped_diverging",
                "error": f"Comment count from {bot_name} is diverging, stopping auto-fix",
            }

        # 3. 分类 comment
        classification = CommentClassifier.quick_classify(body)
        if classification is None:
            # 需要 AI 判断
            try:
                classification = await self._ai_classify(pr_id, comment)
            except Exception as exc:
                logger.error(
                    "bot_handler.classify_error",
                    pr_id=pr_id,
                    comment_id=comment_id,
                    error=str(exc),
                )
                return {
                    "success": False,
                    "action": "classify_failed",
                    "error": str(exc),
                }

        # 持久化分类结果
        self.db.update_comment_classification(pr_id, comment_id, classification)
        logger.info(
            "bot_handler.classified",
            pr_id=pr_id,
            comment_id=comment_id,
            classification=classification,
        )

        # 4. 根据分类执行动作
        if classification == "fixable":
            return {
                "success": True,
                "action": "fixable",
                "classification": classification,
                "error": None,
            }

        elif classification == "false_positive":
            handle_fp = getattr(self.config, "handle_false_positives", True)
            if handle_fp:
                return await self._resolve_with_explanation(
                    pr_id, comment, reason="false_positive"
                )
            return {
                "success": True,
                "action": "skipped_false_positive",
                "classification": classification,
                "error": None,
            }

        elif classification == "informational":
            # 信息性 comment，标记为已处理并准备 resolve
            auto_resolve = getattr(self.config, "auto_resolve", True)
            if auto_resolve:
                self.db.update_comment_status(pr_id, comment_id, "resolved")
                return {
                    "success": True,
                    "action": "resolved_informational",
                    "classification": classification,
                    "error": None,
                }
            return {
                "success": True,
                "action": "skipped_informational",
                "classification": classification,
                "error": None,
            }

        elif classification == "not_applicable":
            return await self._resolve_with_explanation(
                pr_id, comment, reason="not_applicable"
            )

        elif classification == "needs_human":
            self.db.update_comment_status(pr_id, comment_id, "escalated")
            return {
                "success": True,
                "action": "escalated",
                "classification": classification,
                "error": None,
            }

        # 未知分类
        logger.warning(
            "bot_handler.unknown_classification",
            pr_id=pr_id,
            comment_id=comment_id,
            classification=classification,
        )
        return {
            "success": False,
            "action": "unknown_classification",
            "error": f"Unknown classification: {classification}",
        }

    def _is_diverging(self, pr_id: int, bot_name: str) -> bool:
        """检测 bot comment 数量是否呈发散趋势（连续两轮不减反增）"""
        rounds = self.db.get_bot_rounds(pr_id, bot_name)
        if len(rounds) < 2:
            return False

        # 取最近两轮的 comment_count
        recent = rounds[-2:]
        count_prev = recent[0]["comment_count"]
        count_last = recent[1]["comment_count"]

        # 如果最近一轮 comment 数量 >= 上一轮，认为发散
        return count_last >= count_prev

    async def _ai_classify(self, pr_id: int, comment: dict) -> str:
        """使用 Claude 对 comment 进行分类"""
        prompt = (
            "Classify the following code review comment into one of these categories:\n"
            "- fixable: The comment suggests a concrete, automatable code change.\n"
            "- false_positive: The bot's suggestion is incorrect or does not apply.\n"
            "- informational: The comment is purely informational, no action needed.\n"
            "- not_applicable: The suggestion is valid in general but does not apply here.\n"
            "- needs_human: The suggestion requires human judgment or design decisions.\n"
            "\n"
            f"File: {comment.get('file_path', 'N/A')}\n"
            f"Line: {comment.get('line_number', 'N/A')}\n"
            f"Diff hunk:\n{comment.get('diff_hunk', 'N/A')}\n"
            f"\nComment body:\n{comment.get('body', '')}\n"
            "\nRespond with ONLY the category name (e.g. 'fixable')."
        )
        result = await self.claude.run(prompt, read_only=True)
        # 解析结果，取第一个匹配的分类
        valid = {"fixable", "false_positive", "informational", "not_applicable", "needs_human"}
        response = result.strip().lower().strip("'\"")
        if response in valid:
            return response
        # 尝试从响应中提取
        for category in valid:
            if category in response:
                return category
        logger.warning(
            "bot_handler.ai_classify_unexpected",
            pr_id=pr_id,
            response=response,
        )
        return "needs_human"

    async def _resolve_with_explanation(self, pr_id: int, comment: dict, reason: str) -> dict:
        """对误报 comment 回复解释并准备 resolve"""
        comment_id = comment["comment_id"]

        if reason == "false_positive":
            explanation = (
                "This appears to be a false positive. "
                "The current implementation is correct for this context."
            )
        elif reason == "not_applicable":
            explanation = (
                "This suggestion is valid in general, but does not apply "
                "to this specific case."
            )
        else:
            explanation = f"Resolved: {reason}"

        self.db.update_comment_status(
            pr_id, comment_id, "resolved", reply_body=explanation
        )
        self.db.log_audit(pr_id, "bot_comment_resolved", {
            "comment_id": comment_id,
            "reason": reason,
        })

        logger.info(
            "bot_handler.resolved",
            pr_id=pr_id,
            comment_id=comment_id,
            reason=reason,
        )

        return {
            "success": True,
            "action": f"resolved_{reason}",
            "classification": reason,
            "reply_body": explanation,
            "error": None,
        }
