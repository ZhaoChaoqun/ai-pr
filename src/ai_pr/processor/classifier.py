"""Comment 分类辅助工具。

提供基于关键词的快速预分类，减少不必要的 AI 调用。
"""

from __future__ import annotations

import structlog

logger = structlog.get_logger()


class CommentClassifier:
    """Comment 分类辅助工具"""

    FIXABLE_KEYWORDS = [
        "rename", "typo", "format", "style", "indent", "import", "unused",
        "add test", "missing test", "type hint", "type annotation", "nit",
        "s/", "->",  # 常见的建议替换格式
    ]

    NEEDS_HUMAN_KEYWORDS = [
        "should we", "consider", "what about", "why not", "architecture",
        "design", "approach", "alternative", "trade-off", "discuss",
    ]

    @staticmethod
    def quick_classify(body: str) -> str | None:
        """基于关键词的快速预分类，返回 "fixable"/"needs_human"/None(需要AI判断)"""
        if not body:
            return None

        body_lower = body.lower()

        # 先检查 needs_human（优先级更高，避免误修复设计性讨论）
        for keyword in CommentClassifier.NEEDS_HUMAN_KEYWORDS:
            if keyword in body_lower:
                logger.debug(
                    "classifier.quick_match",
                    classification="needs_human",
                    keyword=keyword,
                )
                return "needs_human"

        # 再检查 fixable
        for keyword in CommentClassifier.FIXABLE_KEYWORDS:
            if keyword in body_lower:
                logger.debug(
                    "classifier.quick_match",
                    classification="fixable",
                    keyword=keyword,
                )
                return "fixable"

        # 无法确定，需要 AI 判断
        return None
