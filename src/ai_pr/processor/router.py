"""Comment 来源路由器，区分 bot/human 并分发到对应处理器。"""

from __future__ import annotations

import structlog

logger = structlog.get_logger()


class CommentRouter:
    """Comment 来源路由器"""

    def __init__(self, bot_handler, human_handler, known_bots: dict[str, dict] | None = None):
        self.bot_handler = bot_handler
        self.human_handler = human_handler
        self.known_bots = known_bots or {}

    def classify_author(self, user_login: str, user_type: str) -> str:
        """判断 comment 作者是 bot 还是 human
        返回 "bot" 或 "human"
        """
        # 方式 1: GitHub API 的 type 字段
        if user_type == "Bot":
            return "bot"
        # 方式 2: login 以 [bot] 结尾
        if user_login.endswith("[bot]"):
            return "bot"
        # 方式 3: 在已知 bot 列表中
        if user_login in self.known_bots:
            return "bot"
        return "human"

    async def route(self, pr_id: int, comment: dict) -> dict | None:
        """路由 comment 到对应处理器
        comment dict 包含: comment_id, author, author_type(user.type), body,
            file_path, line_number, diff_hunk, review_id, thread_id
        返回 FixResult dict 或 None
        """
        author_type = self.classify_author(
            comment["author"], comment.get("user_type", "User")
        )
        comment["author_type"] = author_type

        logger.info(
            "comment.routed",
            pr_id=pr_id,
            comment_id=comment.get("comment_id"),
            author=comment["author"],
            author_type=author_type,
        )

        if author_type == "bot":
            return await self.bot_handler.handle(pr_id, comment)
        else:
            return await self.human_handler.handle(pr_id, comment)
