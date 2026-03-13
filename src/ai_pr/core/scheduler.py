from __future__ import annotations
import asyncio
import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler

logger = structlog.get_logger()


class TaskScheduler:
    """任务调度器"""

    def __init__(self, dispatcher, digest_engine, db, config):
        self.dispatcher = dispatcher
        self.digest = digest_engine
        self.db = db
        self.config = config
        self.scheduler = AsyncIOScheduler()

    def setup(self):
        """设置定时任务"""
        # 1. PR 轮询
        poll_interval = self.config.monitor.poll_interval
        self.scheduler.add_job(
            self._poll_all_prs,
            "interval",
            seconds=poll_interval,
            id="pr_poll",
        )

        # 2. Daily Digest
        digest_conf = self.config.digest
        if digest_conf.enabled:
            send_time = digest_conf.send_time
            hour, minute = map(int, send_time.split(":"))
            tz = digest_conf.timezone
            self.scheduler.add_job(
                self.digest.generate_and_send,
                "cron",
                hour=hour,
                minute=minute,
                timezone=tz,
                id="daily_digest",
            )

    async def run_forever(self):
        """启动调度器并运行"""
        self.setup()
        self.scheduler.start()
        logger.info("scheduler_started", poll_interval=self.config.monitor.poll_interval)

        try:
            while True:
                await asyncio.sleep(1)
        except (KeyboardInterrupt, SystemExit):
            logger.info("scheduler_stopping")
            self.scheduler.shutdown()

    async def _poll_all_prs(self):
        """轮询所有监控中的 PR"""
        if not self._is_active_hours():
            logger.debug("outside_active_hours, skipping poll")
            return

        prs = self.db.get_all_open_prs()
        logger.info("polling_prs", count=len(prs))

        for pr in prs:
            try:
                await self.dispatcher.process_pr(pr["id"])
            except Exception:
                logger.exception("pr_process_failed", pr_id=pr["id"])

    def _is_active_hours(self) -> bool:
        """检查当前是否在配置的活跃时间段"""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        active_hours = self.config.monitor.active_hours
        if not active_hours:
            return True  # 未配置则始终活跃

        try:
            start_str, end_str = active_hours.split("-")
            start_h, start_m = map(int, start_str.split(":"))
            end_h, end_m = map(int, end_str.split(":"))

            tz_name = self.config.digest.timezone
            now = datetime.now(ZoneInfo(tz_name))
            current_minutes = now.hour * 60 + now.minute
            start_minutes = start_h * 60 + start_m
            end_minutes = end_h * 60 + end_m

            if start_minutes > end_minutes:
                # 跨午夜 e.g. 22:00-09:00
                return current_minutes >= start_minutes or current_minutes < end_minutes
            else:
                return start_minutes <= current_minutes < end_minutes
        except (ValueError, KeyError):
            return True
