# AI-PR: 技术方案设计文档

---

## 1. 文档概述

本文档基于 AI-PR PRD，详细描述系统的技术架构、模块设计、数据模型、接口定义、部署方案及关键实现细节。

---

## 2. 系统架构

### 2.1 整体架构

```
┌─────────────────────────────────────────────────────────────────┐
│                         AI-PR Service                           │
│                                                                  │
│  ┌──────────┐   ┌──────────┐   ┌──────────┐                    │
│  │ Scheduler │   │ Webhook  │   │   CLI    │                    │
│  │ (cron)    │   │ Server   │   │ (click)  │                    │
│  └─────┬────┘   └────┬─────┘   └────┬─────┘                    │
│        │              │              │                           │
│        └──────┬───────┘              │                           │
│               ▼                      │                           │
│  ┌──────────────────────────┐        │                           │
│  │    Event Dispatcher       │◄──────┘                           │
│  │  (事件驱动 + 任务队列)     │                                   │
│  └────────────┬─────────────┘                                    │
│               │                                                   │
│    ┌──────────┼──────────────────────┐                           │
│    ▼          ▼                      ▼                           │
│ ┌────────┐ ┌────────────┐  ┌──────────────┐                    │
│ │ PR     │ │ Comment    │  │ Reviewer     │                    │
│ │Monitor │ │ Processor  │  │ Nudge Engine │                    │
│ └──┬─────┘ └──┬─────────┘  └──────┬───────┘                    │
│    │          │                    │                              │
│    │    ┌─────┴──────┐             │                              │
│    │    ▼            ▼             │                              │
│    │ ┌────────┐ ┌─────────┐       │                              │
│    │ │ Bot    │ │ Human   │       │                              │
│    │ │Handler │ │ Handler │       │                              │
│    │ └──┬─────┘ └──┬──────┘       │                              │
│    │    └────┬─────┘              │                              │
│    │         ▼                    │                              │
│    │  ┌──────────────┐           │                              │
│    │  │ Claude Code  │           │                              │
│    │  │ Executor     │           │                              │
│    │  └──────┬───────┘           │                              │
│    │         ▼                    │                              │
│    │  ┌──────────────┐           │                              │
│    │  │ Git Manager  │           │                              │
│    │  └──────────────┘           │                              │
│    │                              │                              │
│    ▼                              ▼                              │
│ ┌──────────────┐  ┌───────────────────┐  ┌───────────────┐     │
│ │ Merge Engine │  │ Notification Svc  │  │ Digest Engine │     │
│ └──────────────┘  └───────────────────┘  └───────────────┘     │
│                                                                  │
│  ┌──────────────────────────────────┐                           │
│  │        State Store (SQLite)       │                           │
│  └──────────────────────────────────┘                           │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
        │              │              │              │
        ▼              ▼              ▼              ▼
   ┌─────────┐   ┌─────────┐   ┌─────────┐   ┌─────────┐
   │ GitHub  │   │  Slack  │   │  SMTP   │   │ Claude  │
   │  API    │   │  API    │   │ Server  │   │ Code CLI│
   └─────────┘   └─────────┘   └─────────┘   └─────────┘
```

### 2.2 技术选型

| 组件 | 选型 | 版本 | 说明 |
|------|------|------|------|
| 语言 | Python | ≥ 3.11 | asyncio 支持好，生态丰富 |
| 包管理 | uv | latest | 快速、可靠的 Python 包管理 |
| CLI 框架 | click | 8.x | 成熟的 CLI 开发框架 |
| GitHub API | gh CLI + httpx | latest | 账户切换用 `gh auth switch`，API 调用走 `gh api` 或 httpx + gh token |
| HTTP 客户端 | httpx | 0.27+ | 异步 HTTP，用于 Webhook/Slack |
| 数据库 | SQLite | 内置 | 零配置，轻量状态存储 |
| ORM | sqlite3 + dataclasses | 内置 | 无额外依赖，模型简单 |
| 任务调度 | APScheduler | 3.x | 进程内定时任务调度 |
| AI 引擎 | Claude Code CLI | latest | 通过子进程调用 |
| Slack | slack_sdk | 3.x | 官方 SDK，支持 DM |
| 邮件 | smtplib / aiosmtplib | 内置 | 发送 HTML 邮件 |
| 配置 | tomli / tomllib | 内置(3.11+) | TOML 配置解析 |
| 日志 | structlog | 24.x | 结构化日志 |
| 进程管理 | systemd / launchd | OS 内置 | 守护进程管理 |

---

## 3. 项目结构

```
ai-pr/
├── pyproject.toml              # 项目元数据 & 依赖
├── ai-pr.toml.example          # 配置模板
├── src/
│   └── ai_pr/
│       ├── __init__.py
│       ├── main.py             # 入口，CLI 定义
│       ├── config.py           # 配置加载与校验
│       ├── models.py           # 数据模型定义
│       ├── db.py               # SQLite 数据库操作
│       │
│       ├── core/
│       │   ├── __init__.py
│       │   ├── dispatcher.py   # 事件派发器
│       │   ├── scheduler.py    # 任务调度器
│       │   └── daemon.py       # 守护进程管理
│       │
│       ├── github/
│       │   ├── __init__.py
│       │   ├── client.py       # GitHub API 封装
│       │   ├── pr_monitor.py   # PR 状态监控
│       │   ├── comment.py      # Comment 获取与操作
│       │   └── merge.py        # Merge 操作
│       │
│       ├── processor/
│       │   ├── __init__.py
│       │   ├── router.py       # Comment 来源路由 (bot/human)
│       │   ├── bot_handler.py  # Bot comment 处理
│       │   ├── human_handler.py# Human comment 分析与分类
│       │   └── classifier.py   # Comment 可修复性判定
│       │
│       ├── fixer/
│       │   ├── __init__.py
│       │   ├── claude_code.py  # Claude Code CLI 调用
│       │   ├── git_manager.py  # Git 操作封装
│       │   └── test_runner.py  # 测试执行
│       │
│       ├── notify/
│       │   ├── __init__.py
│       │   ├── slack.py        # Slack 消息 & DM
│       │   ├── email.py        # 邮件发送
│       │   └── digest.py       # Daily Digest 生成
│       │
│       └── nudge/
│           ├── __init__.py
│           ├── engine.py       # 催促引擎
│           └── user_mapping.py # GitHub → Slack 映射
│
├── tests/
│   ├── test_config.py
│   ├── test_pr_monitor.py
│   ├── test_router.py
│   ├── test_bot_handler.py
│   ├── test_claude_code.py
│   ├── test_nudge.py
│   └── test_digest.py
│
└── scripts/
    ├── install-service.sh      # systemd/launchd 安装脚本
    └── setup-webhook.sh        # GitHub Webhook 配置脚本
```

---

## 4. 数据模型

### 4.1 数据库 Schema (SQLite)

```sql
-- 监控中的 PR
CREATE TABLE watched_prs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_owner      TEXT NOT NULL,               -- e.g. "infinity-microsoft"
    repo_name       TEXT NOT NULL,               -- e.g. "picasso"
    pr_number       INTEGER NOT NULL,
    pr_url          TEXT NOT NULL,
    pr_title        TEXT NOT NULL,
    branch_name     TEXT NOT NULL,
    author          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open', -- open | approved | merged | closed
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE(repo_owner, repo_name, pr_number)
);

-- PR review comments 处理记录
CREATE TABLE comment_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id           INTEGER NOT NULL REFERENCES watched_prs(id),
    comment_id      INTEGER NOT NULL,            -- GitHub comment ID
    review_id       INTEGER,                     -- GitHub review ID (if part of a review)
    thread_id       TEXT,                        -- Review thread ID (for resolve)
    author          TEXT NOT NULL,               -- comment 作者
    author_type     TEXT NOT NULL,               -- "human" | "bot"
    bot_name        TEXT,                        -- bot 名称 (if bot)
    body            TEXT NOT NULL,               -- comment 内容
    file_path       TEXT,                        -- 关联文件
    line_number     INTEGER,                     -- 关联行号
    diff_hunk       TEXT,                        -- diff 上下文
    classification  TEXT,                        -- fixable | needs_human | false_positive
                                                 -- | not_applicable | informational
    status          TEXT NOT NULL DEFAULT 'pending',
                                                 -- pending | processing | fixed | resolved
                                                 -- | escalated | skipped | failed
    fix_commit_sha  TEXT,                        -- 修复的 commit SHA
    reply_body      TEXT,                        -- 回复内容
    attempt_count   INTEGER NOT NULL DEFAULT 0,  -- 尝试修复次数
    created_at      TEXT NOT NULL,
    processed_at    TEXT,
    UNIQUE(pr_id, comment_id)
);

-- Bot 处理轮次追踪
CREATE TABLE bot_rounds (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id           INTEGER NOT NULL REFERENCES watched_prs(id),
    bot_name        TEXT NOT NULL,
    round_number    INTEGER NOT NULL,
    comment_count   INTEGER NOT NULL,            -- 本轮 comment 数量
    fixed_count     INTEGER NOT NULL DEFAULT 0,
    commit_sha      TEXT,
    created_at      TEXT NOT NULL
);

-- Reviewer 催促记录
CREATE TABLE nudge_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id           INTEGER NOT NULL REFERENCES watched_prs(id),
    reviewer_login  TEXT NOT NULL,               -- GitHub username
    slack_user_id   TEXT,
    nudge_count     INTEGER NOT NULL DEFAULT 1,
    last_nudged_at  TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE(pr_id, reviewer_login)
);

-- 操作审计日志
CREATE TABLE audit_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id           INTEGER REFERENCES watched_prs(id),
    action          TEXT NOT NULL,               -- comment_detected | fix_applied | commit_pushed
                                                 -- | comment_replied | comment_resolved
                                                 -- | nudge_sent | merge_executed | escalated
    detail          TEXT,                        -- JSON 格式的详细信息
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 索引
CREATE INDEX idx_comments_pr_id ON comment_records(pr_id);
CREATE INDEX idx_comments_status ON comment_records(status);
CREATE INDEX idx_bot_rounds_pr_bot ON bot_rounds(pr_id, bot_name);
CREATE INDEX idx_nudge_pr_reviewer ON nudge_records(pr_id, reviewer_login);
CREATE INDEX idx_audit_pr_id ON audit_log(pr_id);
CREATE INDEX idx_audit_action ON audit_log(action);
```

### 4.2 核心数据类

```python
from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime


class PRStatus(Enum):
    OPEN = "open"
    APPROVED = "approved"
    MERGED = "merged"
    CLOSED = "closed"


class CommentAuthorType(Enum):
    HUMAN = "human"
    BOT = "bot"


class CommentClassification(Enum):
    FIXABLE = "fixable"                   # 可自动修复
    NEEDS_HUMAN = "needs_human"           # 需人工处理
    FALSE_POSITIVE = "false_positive"     # 误报
    NOT_APPLICABLE = "not_applicable"     # 不适用
    INFORMATIONAL = "informational"       # 信息性（忽略）


class CommentStatus(Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    FIXED = "fixed"
    RESOLVED = "resolved"
    ESCALATED = "escalated"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass
class RepoConfig:
    """单个仓库的配置"""
    name: str                           # "owner/repo" 格式
    local_path: Path                    # 本机仓库目录
    gh_account: str                     # gh auth 账户名（如 "chaoqunzhao_microsoft"）
    test_command: str = ""              # 该仓库的测试命令

    @property
    def owner(self) -> str:
        return self.name.split("/")[0]

    @property
    def repo(self) -> str:
        return self.name.split("/")[1]


@dataclass
class PRInfo:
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
    success: bool
    commit_sha: str | None = None
    files_changed: list[str] = field(default_factory=list)
    lines_changed: int = 0
    reply_body: str = ""
    error: str | None = None


@dataclass
class NudgeTarget:
    github_login: str
    slack_user_id: str
    display_name: str
    timezone: str
    nudge_count: int = 0
    last_nudged_at: datetime | None = None
```

---

## 5. 核心模块详细设计

### 5.1 PR Monitor (`github/pr_monitor.py`)

负责轮询检测 PR 状态变化和新 comments。

```python
class PRMonitor:
    """PR 状态监控器"""

    def __init__(self, github_client: GitHubClient, db: Database, config: Config):
        self.gh = github_client
        self.db = db
        self.config = config

    async def check_pr(self, pr_id: int) -> list[Event]:
        """检查单个 PR 的状态变化，返回需要处理的事件列表"""
        pr = self.db.get_pr(pr_id)
        events = []

        # 1. 检查 PR 是否已 merged/closed
        gh_pr = await self.gh.get_pull_request(pr.repo_owner, pr.repo_name, pr.pr_number)
        if gh_pr.state != pr.status:
            events.append(PRStatusChangedEvent(pr_id=pr_id, new_status=gh_pr.state))

        # 2. 获取新 comments（基于上次检查时间）
        last_check = self.db.get_last_check_time(pr_id)
        new_comments = await self.gh.get_new_review_comments(
            pr.repo_owner, pr.repo_name, pr.pr_number, since=last_check
        )
        for comment in new_comments:
            if not self.db.comment_exists(pr_id, comment.id):
                events.append(NewCommentEvent(pr_id=pr_id, comment=comment))

        # 3. 检查 review 状态（是否有新的 approval）
        reviews = await self.gh.get_reviews(pr.repo_owner, pr.repo_name, pr.pr_number)
        current_approvals = {r.user.login for r in reviews if r.state == "APPROVED"}
        stored_approvals = self.db.get_approvals(pr_id)
        if current_approvals - stored_approvals:
            events.append(NewApprovalEvent(pr_id=pr_id, approvers=current_approvals))

        # 4. 检查是否需要催促 reviewer
        if self._should_nudge(pr, reviews):
            pending_reviewers = self._get_pending_reviewers(gh_pr, reviews)
            if pending_reviewers:
                events.append(NudgeNeededEvent(pr_id=pr_id, reviewers=pending_reviewers))

        self.db.update_last_check_time(pr_id)
        return events

    def _should_nudge(self, pr: PRInfo, reviews: list) -> bool:
        """判断是否到了催促时机"""
        pr_age = (datetime.utcnow() - pr.created_at).total_seconds()
        return pr_age >= self.config.nudge.wait_before_nudge

    def _get_pending_reviewers(self, gh_pr, reviews) -> list[str]:
        """获取尚未提交 review 的 reviewer"""
        requested = {r.login for r in gh_pr.requested_reviewers}
        reviewed = {r.user.login for r in reviews}
        return list(requested - reviewed)
```

### 5.2 Comment Source Router (`processor/router.py`)

识别 comment 来源并路由到对应处理器。

```python
class CommentRouter:
    """Comment 来源路由器"""

    def __init__(self, bot_handler: BotHandler, human_handler: HumanHandler, config: Config):
        self.bot_handler = bot_handler
        self.human_handler = human_handler
        self.known_bots = config.bot_reviewers.known_bots

    def classify_author(self, comment: dict) -> CommentAuthorType:
        """判断 comment 作者是 bot 还是 human"""
        user = comment["user"]

        # 方式 1: GitHub API 的 type 字段
        if user.get("type") == "Bot":
            return CommentAuthorType.BOT

        # 方式 2: login 以 [bot] 结尾
        if user["login"].endswith("[bot]"):
            return CommentAuthorType.BOT

        # 方式 3: 在已知 bot 列表中
        if user["login"] in self.known_bots:
            return CommentAuthorType.BOT

        return CommentAuthorType.HUMAN

    async def route(self, pr_id: int, comment: ReviewComment) -> FixResult | None:
        """路由 comment 到对应处理器"""
        if comment.author_type == CommentAuthorType.BOT:
            return await self.bot_handler.handle(pr_id, comment)
        else:
            return await self.human_handler.handle(pr_id, comment)
```

### 5.3 Bot Handler (`processor/bot_handler.py`)

处理 bot reviewer 的 comments。

```python
class BotHandler:
    """Bot Comment 处理器"""

    def __init__(self, claude: ClaudeCodeExecutor, db: Database, config: Config):
        self.claude = claude
        self.db = db
        self.config = config

    async def handle(self, pr_id: int, comment: ReviewComment) -> FixResult | None:
        # 1. 检查是否超过最大处理轮次
        round_count = self.db.get_bot_round_count(pr_id, comment.bot_name)
        if round_count >= self.config.bot_reviewers.max_rounds_per_bot:
            return self._escalate(pr_id, comment, "exceeded max bot fix rounds")

        # 2. 检查趋势：上一轮修复后 comment 数是否增加
        if self._is_diverging(pr_id, comment.bot_name):
            return self._escalate(pr_id, comment, "bot comments increasing after fixes")

        # 3. 使用 Claude 分析 comment 合理性
        classification = await self._classify(comment)
        self.db.update_comment_classification(pr_id, comment.comment_id, classification)

        match classification:
            case CommentClassification.FIXABLE:
                return await self._fix(pr_id, comment)

            case CommentClassification.NEEDS_HUMAN:
                return self._escalate(pr_id, comment, "requires human judgment")

            case CommentClassification.FALSE_POSITIVE:
                return await self._resolve_with_explanation(
                    pr_id, comment, "false positive"
                )

            case CommentClassification.NOT_APPLICABLE:
                return await self._resolve_with_explanation(
                    pr_id, comment, "not applicable to project conventions"
                )

            case CommentClassification.INFORMATIONAL:
                self.db.update_comment_status(
                    pr_id, comment.comment_id, CommentStatus.SKIPPED
                )
                return None

    async def _classify(self, comment: ReviewComment) -> CommentClassification:
        """使用 Claude 分析 bot comment 的合理性"""
        prompt = f"""Analyze this bot review comment and classify it.

Bot: {comment.bot_name}
File: {comment.file_path}:{comment.line_number}
Comment: {comment.body}
Diff context: {comment.diff_hunk}

Classify as one of:
- FIXABLE: A concrete, actionable code change suggestion
- NEEDS_HUMAN: Requires architectural/design decision
- FALSE_POSITIVE: The bot's suggestion is incorrect
- NOT_APPLICABLE: Valid in general but doesn't apply here
- INFORMATIONAL: Just reporting metrics/status, no action needed

Respond with ONLY the classification and a one-line reason."""

        result = await self.claude.run(prompt, read_only=True)
        return self._parse_classification(result)

    def _is_diverging(self, pr_id: int, bot_name: str) -> bool:
        """检测 bot comment 数量是否呈发散趋势"""
        rounds = self.db.get_bot_rounds(pr_id, bot_name)
        if len(rounds) < 2:
            return False
        # 连续两轮 comment 数量递增则判定为发散
        return rounds[-1].comment_count >= rounds[-2].comment_count

    async def _fix(self, pr_id: int, comment: ReviewComment) -> FixResult:
        """修复 bot comment"""
        # 委托给 Claude Code Executor（与 human handler 共用）
        ...

    async def _resolve_with_explanation(
        self, pr_id: int, comment: ReviewComment, reason: str
    ) -> FixResult:
        """对误报/不适用的 comment 回复解释并 resolve"""
        explanation = await self.claude.run(
            f"Write a brief, polite reply explaining why this bot suggestion "
            f"is {reason}. Comment: {comment.body}",
            read_only=True,
        )
        await self.gh.reply_to_comment(pr_id, comment.comment_id, explanation)
        await self.gh.resolve_thread(pr_id, comment.thread_id)
        return FixResult(success=True, reply_body=explanation)
```

### 5.4 Human Comment Handler (`processor/human_handler.py`)

处理人类 reviewer 的 comments。

```python
class HumanHandler:
    """Human Comment 处理器"""

    def __init__(self, claude: ClaudeCodeExecutor, db: Database, config: Config):
        self.claude = claude
        self.db = db
        self.config = config

    async def handle(self, pr_id: int, comment: ReviewComment) -> FixResult | None:
        # 1. 分类
        classification = await self._classify(comment)
        self.db.update_comment_classification(pr_id, comment.comment_id, classification)

        # 2. 检查修复尝试次数
        if comment.attempt_count >= self.config.auto_fix.max_retries:
            return self._escalate(pr_id, comment, "max retries exceeded")

        match classification:
            case CommentClassification.FIXABLE:
                return await self._fix(pr_id, comment)
            case _:
                return self._escalate(pr_id, comment, classification.value)

    async def _classify(self, comment: ReviewComment) -> CommentClassification:
        """使用 Claude 判断 comment 是否可自动修复"""
        prompt = f"""Analyze this PR review comment. Determine if it can be
automatically fixed by modifying code, or if it requires human judgment.

Reviewer: {comment.author}
File: {comment.file_path}:{comment.line_number}
Comment: {comment.body}
Diff context: {comment.diff_hunk}

FIXABLE examples: rename variable, add error handling, fix typo, add test,
  adjust formatting, add type annotation.
NEEDS_HUMAN examples: architecture discussion, design choice, requirement
  question, ambiguous suggestion, needs product decision.

Respond with ONLY: FIXABLE or NEEDS_HUMAN, followed by a one-line reason."""

        result = await self.claude.run(prompt, read_only=True)
        return self._parse_classification(result)
```

### 5.5 Claude Code Executor (`fixer/claude_code.py`)

封装 Claude Code CLI 的调用。

```python
import asyncio
import json
import subprocess
from pathlib import Path


class ClaudeCodeExecutor:
    """Claude Code CLI 调用封装"""

    def __init__(self, config: Config):
        self.config = config
        self.workspace_root = Path(config.workspace_dir)

    async def fix_comment(
        self,
        repo_dir: Path,
        comment: ReviewComment,
        pr_context: PRInfo,
    ) -> FixResult:
        """调用 Claude Code 修复单个 comment"""

        prompt = self._build_fix_prompt(comment, pr_context)

        try:
            result = await self.run(
                prompt,
                cwd=repo_dir,
                allowed_tools=[
                    "Read", "Edit", "Write", "Glob", "Grep", "Bash",
                ],
            )

            # 检查 git diff 获取变更
            diff = await self._git_diff(repo_dir)
            if not diff:
                return FixResult(
                    success=False,
                    error="Claude Code made no changes",
                )

            files_changed = await self._get_changed_files(repo_dir)
            lines_changed = await self._count_changed_lines(repo_dir)

            # 安全检查
            if len(files_changed) > self.config.safety.max_files_changed:
                await self._git_reset(repo_dir)
                return FixResult(
                    success=False,
                    error=f"Too many files changed: {len(files_changed)}",
                )

            if lines_changed > self.config.safety.max_lines_changed:
                await self._git_reset(repo_dir)
                return FixResult(
                    success=False,
                    error=f"Too many lines changed: {lines_changed}",
                )

            # 检查是否触及 blocked paths
            for f in files_changed:
                if self._is_blocked_path(f):
                    await self._git_reset(repo_dir)
                    return FixResult(
                        success=False,
                        error=f"Blocked path modified: {f}",
                    )

            return FixResult(
                success=True,
                files_changed=files_changed,
                lines_changed=lines_changed,
                reply_body=self._generate_reply(comment, files_changed),
            )

        except asyncio.TimeoutError:
            return FixResult(success=False, error="Claude Code timed out")
        except Exception as e:
            return FixResult(success=False, error=str(e))

    async def run(
        self,
        prompt: str,
        cwd: Path | None = None,
        read_only: bool = False,
        allowed_tools: list[str] | None = None,
    ) -> str:
        """调用 claude CLI"""
        cmd = ["claude", "-p", "--output-format", "json"]

        if allowed_tools:
            for tool in allowed_tools:
                cmd.extend(["--allowedTools", tool])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )

        stdout, stderr = await asyncio.wait_for(
            proc.communicate(input=prompt.encode()),
            timeout=300,  # 5 分钟超时
        )

        if proc.returncode != 0:
            raise RuntimeError(f"Claude Code failed: {stderr.decode()}")

        output = json.loads(stdout.decode())
        return output.get("result", "")

    def _build_fix_prompt(self, comment: ReviewComment, pr: PRInfo) -> str:
        """构造给 Claude Code 的修复 prompt"""
        return f"""You are fixing a PR review comment. Make minimal, targeted changes.

PR: {pr.pr_title} (#{pr.pr_number})
Repository: {pr.repo_owner}/{pr.repo_name}

Review Comment:
  Author: {comment.author} ({"bot" if comment.author_type == CommentAuthorType.BOT else "human reviewer"})
  File: {comment.file_path}, Line: {comment.line_number}
  Comment: {comment.body}

Diff context:
{comment.diff_hunk}

Instructions:
1. Read the relevant file(s) to understand the full context
2. Make the minimal change to address the reviewer's feedback
3. If the comment asks for tests, add/modify tests accordingly
4. Do NOT make changes beyond what the reviewer requested
5. Do NOT add unnecessary comments or docstrings"""

    def _generate_reply(self, comment: ReviewComment, files_changed: list[str]) -> str:
        """生成对 reviewer 的回复"""
        files_str = ", ".join(f"`{f}`" for f in files_changed)
        return (
            f"Addressed in the latest commit. "
            f"Changed: {files_str}. "
            f"Please review the update."
        )
```

### 5.6 Git Manager (`fixer/git_manager.py`)

封装所有 Git 操作。

```python
class GitManager:
    """Git 操作管理器"""

    def __init__(self, config: Config):
        self.config = config
        # 构建 repo_name -> RepoConfig 的映射
        self.repo_map: dict[str, RepoConfig] = {
            r.name: r for r in config.repos
        }

    def _get_repo_config(self, pr: PRInfo) -> RepoConfig:
        """获取 PR 对应仓库的配置"""
        key = f"{pr.repo_owner}/{pr.repo_name}"
        if key not in self.repo_map:
            raise ConfigError(f"Repo {key} not configured in [[repos]]")
        return self.repo_map[key]

    async def ensure_repo(self, pr: PRInfo) -> Path:
        """确保本地仓库代码最新，使用配置的 local_path"""
        repo_config = self._get_repo_config(pr)
        repo_dir = Path(repo_config.local_path)

        if not repo_dir.exists():
            raise ConfigError(
                f"Local repo path does not exist: {repo_dir}\n"
                f"Please clone the repo first: git clone https://github.com/{pr.repo_owner}/{pr.repo_name}.git {repo_dir}"
            )

        # 切换到该仓库对应的 gh 账户
        await self._switch_gh_account(repo_config.gh_account)

        # fetch 最新代码
        await self._run_git(["fetch", "origin"], cwd=repo_dir)

        # checkout PR 分支
        await self._run_git(["checkout", pr.branch_name], cwd=repo_dir)
        await self._run_git(["pull", "origin", pr.branch_name], cwd=repo_dir)

        return repo_dir

    async def _switch_gh_account(self, account: str):
        """切换 gh CLI 的 active 账户"""
        proc = await asyncio.create_subprocess_exec(
            "gh", "auth", "switch", "--user", account,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise ConfigError(
                f"Failed to switch gh account to {account}: {stderr.decode()}\n"
                f"Make sure the account is logged in: gh auth login"
            )

        return repo_dir

    async def commit_and_push(
        self, repo_dir: Path, message: str, pr: PRInfo
    ) -> str:
        """提交并推送修改"""
        await self._run_git(["add", "-A"], cwd=repo_dir)

        # commit
        await self._run_git(
            ["commit", "-m", message],
            cwd=repo_dir,
        )

        # 获取 commit SHA
        sha = await self._run_git(
            ["rev-parse", "HEAD"],
            cwd=repo_dir,
        )

        # push
        await self._run_git(
            ["push", "origin", pr.branch_name],
            cwd=repo_dir,
        )

        return sha.strip()

    async def _run_git(self, args: list[str], cwd: Path | None = None) -> str:
        proc = await asyncio.create_subprocess_exec(
            "git", *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise GitError(f"git {' '.join(args)} failed: {stderr.decode()}")
        return stdout.decode()
```

### 5.7 Reviewer Nudge Engine (`nudge/engine.py`)

```python
from datetime import datetime
from zoneinfo import ZoneInfo


class NudgeEngine:
    """Reviewer 催促引擎"""

    def __init__(self, slack: SlackClient, db: Database, config: Config):
        self.slack = slack
        self.db = db
        self.config = config
        self.user_mapping = config.nudge.user_mapping

    async def nudge_pending_reviewers(
        self, pr_id: int, pending_reviewers: list[str]
    ) -> list[str]:
        """对未 review 的 reviewer 发送 Slack DM，返回成功催促的列表"""
        pr = self.db.get_pr(pr_id)
        nudged = []

        for reviewer_login in pending_reviewers:
            # 查找 Slack 映射
            mapping = self.user_mapping.get(reviewer_login)
            if not mapping:
                continue

            # 检查催促次数上限
            record = self.db.get_nudge_record(pr_id, reviewer_login)
            if record and record.nudge_count >= self.config.nudge.max_nudges_per_reviewer:
                continue

            # 检查催促间隔
            if record and record.last_nudged_at:
                elapsed = (datetime.utcnow() - record.last_nudged_at).total_seconds()
                if elapsed < self.config.nudge.nudge_interval:
                    continue

            # 检查 reviewer 工作时间
            if self.config.nudge.respect_working_hours:
                if not self._is_working_hours(mapping["timezone"]):
                    continue

            # 发送 Slack DM
            message = self._render_message(pr, reviewer_login, mapping)
            success = await self.slack.send_dm(mapping["slack_id"], message)

            if success:
                self.db.upsert_nudge_record(pr_id, reviewer_login, mapping["slack_id"])
                nudged.append(reviewer_login)

        return nudged

    def _is_working_hours(self, timezone: str) -> bool:
        """判断当前是否在 reviewer 的工作时间内"""
        tz = ZoneInfo(timezone)
        now = datetime.now(tz)

        # 周末不催
        if now.weekday() >= 5:
            return False

        start_hour, end_hour = self._parse_hours(
            self.config.nudge.default_working_hours
        )
        return start_hour <= now.hour < end_hour

    def _render_message(self, pr: PRInfo, reviewer_login: str, mapping: dict) -> str:
        """渲染催促消息"""
        template = self.config.nudge.message_template
        wait_hours = (datetime.utcnow() - pr.created_at).total_seconds() / 3600

        return template.format(
            reviewer_name=reviewer_login,
            pr_url=pr.pr_url,
            pr_title=pr.pr_title,
            author_name=pr.author,
            wait_hours=f"{wait_hours:.0f}",
        )
```

### 5.8 Digest Engine (`notify/digest.py`)

```python
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import aiosmtplib


class DigestEngine:
    """Daily Digest 邮件生成与发送"""

    def __init__(self, db: Database, gh: GitHubClient, config: Config):
        self.db = db
        self.gh = gh
        self.config = config

    async def generate_and_send(self):
        """生成并发送每日摘要"""
        prs = self.db.get_all_open_prs()
        digest = await self._categorize_prs(prs)
        html = self._render_html(digest)
        await self._send_email(html, digest["summary"])

    async def _categorize_prs(self, prs: list[PRInfo]) -> dict:
        """将 PR 按状态分类"""
        result = {
            "ready_to_merge": [],       # ✅ approved + CI passed
            "ai_fixed": [],             # 🔧 AI 已修复，等 re-review
            "needs_human": [],          # ⚠️ 需人工处理
            "waiting_review": [],       # ⏳ 等待 review
            "summary": {},
        }

        for pr in prs:
            reviews = await self.gh.get_reviews(
                pr.repo_owner, pr.repo_name, pr.pr_number
            )
            checks = await self.gh.get_check_runs(
                pr.repo_owner, pr.repo_name, pr.branch_name
            )

            has_approval = any(r.state == "APPROVED" for r in reviews)
            ci_passed = all(c.conclusion == "success" for c in checks)
            has_pending_reviewers = bool(
                await self.gh.get_pending_reviewers(
                    pr.repo_owner, pr.repo_name, pr.pr_number
                )
            )

            # 获取 comment 处理状态
            comments = self.db.get_comments_for_pr(pr.id)
            escalated = [c for c in comments if c.status == CommentStatus.ESCALATED]
            fixed = [c for c in comments if c.status == CommentStatus.FIXED]

            if has_approval and ci_passed:
                result["ready_to_merge"].append(
                    {"pr": pr, "approvers": [r.user.login for r in reviews if r.state == "APPROVED"]}
                )
            elif escalated:
                result["needs_human"].append({"pr": pr, "escalated_comments": escalated})
            elif fixed and not has_approval:
                result["ai_fixed"].append({"pr": pr, "fixed_comments": fixed})
            elif has_pending_reviewers:
                nudge_records = self.db.get_nudge_records_for_pr(pr.id)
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

    def _render_html(self, digest: dict) -> str:
        """渲染 HTML 邮件内容"""
        date_str = datetime.now().strftime("%m 月 %d 日")
        s = digest["summary"]
        subject_parts = []
        if s["needs_human"]:
            subject_parts.append(f"{s['needs_human']} 个 PR 需关注")
        if s["ready_to_merge"]:
            subject_parts.append(f"{s['ready_to_merge']} 个可 merge")

        html = f"""
        <html><body style="font-family: monospace; padding: 20px;">
        <h2>AI-PR Daily Digest — {date_str}</h2>
        """

        # ✅ 可以 Merge
        if digest["ready_to_merge"]:
            html += '<h3 style="color: #22c55e;">✅ 可以 Merge</h3>'
            for item in digest["ready_to_merge"]:
                pr = item["pr"]
                approvers = ", ".join(f"@{a}" for a in item["approvers"])
                html += f"""
                <div style="margin: 10px 0; padding: 10px; background: #f0fdf4; border-radius: 4px;">
                    <strong>#{pr.pr_number}</strong> - {pr.pr_title}<br>
                    Approved by: {approvers}<br>
                    <a href="{pr.pr_url}">→ 点击查看</a>
                </div>"""

        # 🔧 AI 已修复
        if digest["ai_fixed"]:
            html += '<h3 style="color: #3b82f6;">🔧 AI 已自动修复（等待 Re-review）</h3>'
            for item in digest["ai_fixed"]:
                pr = item["pr"]
                html += f"""
                <div style="margin: 10px 0; padding: 10px; background: #eff6ff; border-radius: 4px;">
                    <strong>#{pr.pr_number}</strong> - {pr.pr_title}<br>
                    已处理 {len(item['fixed_comments'])} 条 comments<br>
                    <a href="{pr.pr_url}">→ 点击查看</a>
                </div>"""

        # ⚠️ 需人工处理
        if digest["needs_human"]:
            html += '<h3 style="color: #f59e0b;">⚠️ 需要你人工处理</h3>'
            for item in digest["needs_human"]:
                pr = item["pr"]
                html += f"""
                <div style="margin: 10px 0; padding: 10px; background: #fffbeb; border-radius: 4px;">
                    <strong>#{pr.pr_number}</strong> - {pr.pr_title}<br>
                    {len(item['escalated_comments'])} 条 comment 需要你处理<br>
                    <a href="{pr.pr_url}">→ 点击查看</a>
                </div>"""

        # ⏳ 等待 Review
        if digest["waiting_review"]:
            html += '<h3 style="color: #6b7280;">⏳ 等待 Review</h3>'
            for item in digest["waiting_review"]:
                pr = item["pr"]
                nudge_info = ", ".join(
                    f"@{n.reviewer_login} (已催{n.nudge_count}次)"
                    for n in item["nudge_records"]
                )
                html += f"""
                <div style="margin: 10px 0; padding: 10px; background: #f9fafb; border-radius: 4px;">
                    <strong>#{pr.pr_number}</strong> - {pr.pr_title}<br>
                    催促情况: {nudge_info or "尚未催促"}<br>
                    <a href="{pr.pr_url}">→ 点击查看</a>
                </div>"""

        # 📊 汇总
        html += f"""
        <hr>
        <p><strong>📊 汇总:</strong> 监控中 {s['total']} 个 PR |
        可 merge {s['ready_to_merge']} | AI 已修复 {s['ai_fixed']} |
        需人工 {s['needs_human']} | 等待 review {s['waiting_review']}</p>
        </body></html>"""

        return html

    async def _send_email(self, html: str, summary: dict):
        """发送邮件"""
        date_str = datetime.now().strftime("%m 月 %d 日")
        parts = []
        if summary["needs_human"]:
            parts.append(f"{summary['needs_human']} 个 PR 需关注")
        if summary["ready_to_merge"]:
            parts.append(f"{summary['ready_to_merge']} 个可 merge")
        subject = f"[AI-PR Daily Digest] {date_str} — {', '.join(parts) or '一切正常'}"

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = self.config.digest.email_from
        msg["To"] = self.config.digest.email_to
        msg.attach(MIMEText(html, "html"))

        await aiosmtplib.send(
            msg,
            hostname=self.config.digest.smtp_host,
            port=self.config.digest.smtp_port,
            use_tls=True,
        )
```

### 5.9 Event Dispatcher (`core/dispatcher.py`)

事件驱动的中央派发器，定义主处理循环。

```python
class EventDispatcher:
    """事件派发器 — 系统核心调度"""

    def __init__(
        self,
        pr_monitor: PRMonitor,
        router: CommentRouter,
        fixer: ClaudeCodeExecutor,
        git: GitManager,
        gh: GitHubClient,
        nudge: NudgeEngine,
        merge: MergeEngine,
        notify: NotificationService,
        db: Database,
    ):
        self.pr_monitor = pr_monitor
        self.router = router
        self.fixer = fixer
        self.git = git
        self.gh = gh
        self.nudge = nudge
        self.merge = merge
        self.notify = notify
        self.db = db

    async def process_pr(self, pr_id: int):
        """处理单个 PR 的完整流程"""
        events = await self.pr_monitor.check_pr(pr_id)

        for event in events:
            match event:
                case NewCommentEvent(pr_id=pid, comment=comment):
                    await self._handle_new_comment(pid, comment)

                case NudgeNeededEvent(pr_id=pid, reviewers=reviewers):
                    await self.nudge.nudge_pending_reviewers(pid, reviewers)

                case NewApprovalEvent(pr_id=pid, approvers=approvers):
                    await self._check_merge_ready(pid)

                case PRStatusChangedEvent(pr_id=pid, new_status=status):
                    self.db.update_pr_status(pid, status)

    async def _handle_new_comment(self, pr_id: int, comment: ReviewComment):
        """处理新 comment 的完整流程"""
        pr = self.db.get_pr(pr_id)
        self.db.save_comment(pr_id, comment)

        # 1. 路由并处理
        result = await self.router.route(pr_id, comment)

        if result is None:
            return

        if not result.success:
            # 修复失败，通知开发者
            await self.notify.send_fix_failed(pr, comment, result.error)
            self.db.update_comment_status(
                pr_id, comment.comment_id, CommentStatus.FAILED
            )
            return

        # 2. 确保本地仓库就绪
        repo_dir = await self.git.ensure_repo(pr)

        # 3. 运行测试（如果配置了）
        if self.config.auto_fix.run_tests:
            test_passed = await self._run_tests(repo_dir)
            if not test_passed:
                await self.git.reset_changes(repo_dir)
                await self.notify.send_test_failed(pr, comment)
                self.db.update_comment_status(
                    pr_id, comment.comment_id, CommentStatus.FAILED
                )
                return

        # 4. 提交并推送
        commit_msg = f"{self.config.auto_fix.commit_prefix} address review comment from {comment.author}"
        sha = await self.git.commit_and_push(repo_dir, commit_msg, pr)

        # 5. 回复 comment
        await self.gh.reply_to_comment(
            pr.repo_owner, pr.repo_name, pr.pr_number,
            comment.comment_id, result.reply_body,
        )

        # 6. Resolve thread (if applicable)
        if comment.thread_id:
            await self.gh.resolve_thread(
                pr.repo_owner, pr.repo_name, pr.pr_number,
                comment.thread_id,
            )

        # 7. 更新状态
        self.db.update_comment_status(
            pr_id, comment.comment_id, CommentStatus.FIXED, commit_sha=sha,
        )

        # 8. 审计日志
        self.db.log_audit(pr_id, "fix_applied", {
            "comment_id": comment.comment_id,
            "commit_sha": sha,
            "files_changed": result.files_changed,
        })

    async def _check_merge_ready(self, pr_id: int):
        """检查是否满足自动 merge 条件"""
        if not self.config.auto_merge.enabled:
            return
        await self.merge.try_merge(pr_id)
```

### 5.10 Scheduler (`core/scheduler.py`)

定时任务调度。

```python
from apscheduler.schedulers.asyncio import AsyncIOScheduler


class TaskScheduler:
    """任务调度器"""

    def __init__(self, dispatcher: EventDispatcher, digest: DigestEngine,
                 db: Database, config: Config):
        self.dispatcher = dispatcher
        self.digest = digest
        self.db = db
        self.config = config
        self.scheduler = AsyncIOScheduler()

    def start(self):
        """启动所有定时任务"""

        # 1. PR 轮询检查
        self.scheduler.add_job(
            self._poll_all_prs,
            "interval",
            seconds=self.config.monitor.poll_interval,
            id="pr_poll",
        )

        # 2. Daily Digest
        if self.config.digest.enabled:
            hour, minute = map(int, self.config.digest.send_time.split(":"))
            self.scheduler.add_job(
                self.digest.generate_and_send,
                "cron",
                hour=hour,
                minute=minute,
                timezone=self.config.digest.timezone,
                id="daily_digest",
            )

        self.scheduler.start()

    async def _poll_all_prs(self):
        """轮询所有监控中的 PR"""
        # 检查是否在活跃时间段
        if not self._is_active_hours():
            return

        prs = self.db.get_all_open_prs()
        for pr in prs:
            try:
                await self.dispatcher.process_pr(pr.id)
            except Exception as e:
                logger.error("Failed to process PR", pr_id=pr.id, error=str(e))

    def _is_active_hours(self) -> bool:
        """检查当前是否在配置的活跃时间段"""
        ...
```

---

## 6. 外部接口定义

### 6.1 GitHub API 使用清单

| API | 用途 | 方法 |
|-----|------|------|
| `GET /repos/{owner}/{repo}/pulls/{pr}` | 获取 PR 信息 | `get_pull_request()` |
| `GET /repos/{owner}/{repo}/pulls/{pr}/reviews` | 获取 review 列表 | `get_reviews()` |
| `GET /repos/{owner}/{repo}/pulls/{pr}/comments` | 获取 review comments | `get_review_comments()` |
| `GET /repos/{owner}/{repo}/pulls/{pr}/requested_reviewers` | 获取 requested reviewers | `get_requested_reviewers()` |
| `POST /repos/{owner}/{repo}/pulls/{pr}/comments/{id}/replies` | 回复 comment | `reply_to_comment()` |
| `POST /repos/{owner}/{repo}/pulls/{pr}/reviews` | 提交 review | `submit_review()` |
| `PUT /repos/{owner}/{repo}/pulls/{pr}/merge` | Merge PR | `merge_pr()` |
| `GET /repos/{owner}/{repo}/commits/{ref}/check-runs` | 获取 CI 状态 | `get_check_runs()` |
| GraphQL: `resolveReviewThread` | Resolve review thread | `resolve_thread()` |

**GraphQL 用于 resolve thread（REST API 不支持）：**

```graphql
mutation ResolveThread($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) {
    thread {
      isResolved
    }
  }
}
```

### 6.2 Slack API 使用清单

| API | 用途 | 方法 |
|-----|------|------|
| `POST chat.postMessage` | 发送频道消息（通知） | `send_message()` |
| `POST conversations.open` | 打开与用户的 DM 会话 | `open_dm()` |
| `POST chat.postMessage` (to DM channel) | 发送私信催促 | `send_dm()` |
| `POST users.lookupByEmail` | 通过邮箱查找用户（辅助建立映射） | `lookup_user()` |

**所需 Slack Bot Token Scopes：**
- `chat:write` — 发送消息
- `im:write` — 发送 DM
- `users:read` — 查询用户信息
- `users:read.email` — 通过邮箱查询用户

### 6.3 Claude Code CLI 接口

```bash
# 标准调用（JSON 输出）
claude -p --output-format json "prompt text"

# 限制可用工具
claude -p --output-format json \
  --allowedTools Read --allowedTools Edit --allowedTools Write \
  --allowedTools Glob --allowedTools Grep --allowedTools Bash \
  "prompt text"

# 只读模式（用于分类判断，不修改文件）
claude -p --output-format json \
  --allowedTools Read --allowedTools Glob --allowedTools Grep \
  "analyze this comment..."
```

**JSON 输出格式：**

```json
{
  "result": "The actual text response from Claude",
  "cost": { "input_tokens": 1234, "output_tokens": 567 },
  "duration_ms": 12345
}
```

---

## 7. 批处理策略

当同一轮 review 有多条 comments 时，逐条处理会导致多次 push → 多次 bot 重新扫描。采用批处理策略：

```python
class BatchProcessor:
    """批量处理同一轮 review 的 comments"""

    async def process_batch(self, pr_id: int, comments: list[ReviewComment]):
        """批量处理一组 comments"""
        pr = self.db.get_pr(pr_id)
        repo_dir = await self.git.ensure_repo(pr)

        fixed_comments = []
        escalated_comments = []

        # 1. 按文件分组，减少上下文切换
        by_file = self._group_by_file(comments)

        for file_path, file_comments in by_file.items():
            # 构建一个包含该文件所有 comments 的复合 prompt
            prompt = self._build_batch_prompt(pr, file_path, file_comments)
            result = await self.claude.run(prompt, cwd=repo_dir)

            for c in file_comments:
                if result.success:
                    fixed_comments.append(c)
                else:
                    escalated_comments.append(c)

        # 2. 运行测试（只跑一次）
        if self.config.auto_fix.run_tests and fixed_comments:
            test_passed = await self._run_tests(repo_dir)
            if not test_passed:
                await self.git.reset_changes(repo_dir)
                # 全部回退，通知开发者
                return

        # 3. 一次性提交
        if fixed_comments:
            msg = f"{self.config.auto_fix.commit_prefix} address {len(fixed_comments)} review comments"
            sha = await self.git.commit_and_push(repo_dir, msg, pr)

            # 4. 逐条回复并 resolve
            for comment in fixed_comments:
                await self.gh.reply_to_comment(...)
                await self.gh.resolve_thread(...)
```

---

## 8. 错误处理与重试

### 8.1 重试策略

```python
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type


class RetryPolicy:
    """统一重试策略"""

    # GitHub API 重试（rate limit、网络波动）
    github_retry = retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((httpx.HTTPStatusError, httpx.ConnectError)),
    )

    # Claude Code 重试（超时、进程失败）
    claude_retry = retry(
        stop=stop_after_attempt(2),
        wait=wait_exponential(multiplier=1, min=5, max=60),
        retry=retry_if_exception_type((asyncio.TimeoutError, RuntimeError)),
    )

    # Slack API 重试
    slack_retry = retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
    )
```

### 8.2 GitHub Rate Limit 处理

```python
class GitHubClient:
    async def _request(self, method: str, url: str, **kwargs) -> dict:
        response = await self.client.request(method, url, **kwargs)

        # 检查 rate limit
        remaining = int(response.headers.get("X-RateLimit-Remaining", 999))
        if remaining < 10:
            reset_time = int(response.headers.get("X-RateLimit-Reset", 0))
            wait_seconds = reset_time - time.time()
            if wait_seconds > 0:
                logger.warning("Rate limit low, waiting", seconds=wait_seconds)
                await asyncio.sleep(wait_seconds)

        # 使用 ETag 条件请求减少消耗
        etag = response.headers.get("ETag")
        if etag:
            self._etag_cache[url] = etag

        return response.json()
```

---

## 9. 安全实现

### 9.1 Token 管理

```python
class Config:
    @staticmethod
    def load_token(key: str, env_var: str) -> str:
        """优先从环境变量读取 token，不在配置文件中存储明文"""
        value = os.environ.get(env_var)
        if value:
            return value

        # 尝试从 keyring/keychain 读取
        import keyring
        value = keyring.get_password("ai-pr", key)
        if value:
            return value

        raise ConfigError(f"Token not found: set {env_var} or use `ai-pr init`")
```

支持的 token 加载方式优先级：
1. 环境变量（`GITHUB_TOKEN`, `SLACK_BOT_TOKEN`）
2. 系统 keychain（macOS Keychain / Linux Secret Service）
3. 配置文件（仅开发环境，不推荐）

### 9.2 变更安全检查

```python
class SafetyChecker:
    """变更安全检查器"""

    def __init__(self, config: Config):
        self.max_files = config.safety.max_files_changed
        self.max_lines = config.safety.max_lines_changed
        self.blocked_paths = config.safety.blocked_paths

    def check(self, files_changed: list[str], lines_changed: int) -> tuple[bool, str]:
        """检查变更是否在安全范围内"""
        if len(files_changed) > self.max_files:
            return False, f"Files changed ({len(files_changed)}) exceeds limit ({self.max_files})"

        if lines_changed > self.max_lines:
            return False, f"Lines changed ({lines_changed}) exceeds limit ({self.max_lines})"

        for f in files_changed:
            for pattern in self.blocked_paths:
                if fnmatch.fnmatch(f, pattern):
                    return False, f"Blocked path modified: {f} (matches {pattern})"

        return True, ""
```

---

## 10. CLI 实现

```python
import click
from rich.console import Console
from rich.table import Table

console = Console()


@click.group()
def cli():
    """AI-PR: 自动化 PR Review 响应工具"""
    pass


@cli.command()
def init():
    """初始化配置"""
    # 交互式引导：GitHub token, Slack token, 邮箱等
    ...


@cli.command()
@click.argument("pr_url")
def watch(pr_url: str):
    """将 PR 加入监控"""
    owner, repo, pr_number = parse_pr_url(pr_url)
    # 通过 GitHub API 获取 PR 信息并存入数据库
    ...
    console.print(f"[green]已添加监控:[/green] {pr_url}")


@cli.command()
def list():
    """列出监控中的 PR"""
    prs = db.get_all_open_prs()
    table = Table(title="监控中的 PR")
    table.add_column("PR", style="cyan")
    table.add_column("标题")
    table.add_column("状态", style="green")
    table.add_column("Comments")
    table.add_column("最后更新")

    for pr in prs:
        comments = db.get_comments_for_pr(pr.id)
        fixed = len([c for c in comments if c.status == CommentStatus.FIXED])
        pending = len([c for c in comments if c.status == CommentStatus.PENDING])
        table.add_row(
            f"#{pr.pr_number}",
            pr.pr_title[:50],
            pr.status.value,
            f"✅{fixed} ⏳{pending}",
            pr.updated_at,
        )

    console.print(table)


@cli.command()
def dashboard():
    """PR 状态仪表盘"""
    # 终端版 daily digest — 与邮件内容对齐
    ...


@cli.command()
@click.argument("pr_url")
def nudge(pr_url: str):
    """手动催促 reviewer"""
    ...


@cli.group()
def daemon():
    """守护进程管理"""
    pass


@daemon.command()
def start():
    """启动守护进程"""
    ...


@daemon.command()
def stop():
    """停止守护进程"""
    ...


@cli.group()
def mapping():
    """GitHub → Slack 用户映射管理"""
    pass


@mapping.command("add")
@click.argument("github_username")
@click.argument("slack_user_id")
@click.option("--timezone", default="America/Los_Angeles")
def mapping_add(github_username, slack_user_id, timezone):
    """添加用户映射"""
    ...


@cli.group()
def repo():
    """仓库配置管理"""
    pass


@repo.command("add")
@click.argument("repo_name")  # owner/repo 格式
@click.argument("local_path")
@click.option("--test-command", default="", help="测试命令，如 'pytest', 'npm test'")
@click.option("--token", default=None, help="该仓库使用的 GitHub token（覆盖全局）")
def repo_add(repo_name: str, local_path: str, test_command: str, token: str | None):
    """添加仓库配置"""
    path = Path(local_path).expanduser().resolve()
    if not path.exists():
        console.print(f"[red]路径不存在:[/red] {path}")
        return
    if not (path / ".git").exists():
        console.print(f"[red]不是 Git 仓库:[/red] {path}")
        return
    config_manager.add_repo(repo_name, str(path), test_command, token)
    console.print(f"[green]已添加仓库:[/green] {repo_name} → {path}")


@repo.command("list")
def repo_list():
    """列出已配置的仓库"""
    repos = config_manager.get_repos()
    table = Table(title="已配置仓库")
    table.add_column("仓库", style="cyan")
    table.add_column("本地路径")
    table.add_column("测试命令")
    table.add_column("Token")

    for r in repos:
        table.add_row(
            r.name,
            str(r.local_path),
            r.test_command or "(未配置)",
            "自定义" if r.github_token else "全局",
        )
    console.print(table)


@repo.command("remove")
@click.argument("repo_name")
def repo_remove(repo_name: str):
    """移除仓库配置"""
    config_manager.remove_repo(repo_name)
    console.print(f"[yellow]已移除仓库:[/yellow] {repo_name}")
```

---

## 11. 守护进程部署

### 11.1 macOS launchd

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.ai-pr.daemon</string>
    <key>ProgramArguments</key>
    <array>
        <string>/Users/zhaochaoqun/.local/bin/ai-pr</string>
        <string>daemon</string>
        <string>start</string>
        <string>--foreground</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/Users/zhaochaoqun/.ai-pr/logs/stdout.log</string>
    <key>StandardErrorPath</key>
    <string>/Users/zhaochaoqun/.ai-pr/logs/stderr.log</string>
</dict>
</plist>
```

### 11.2 Linux systemd

```ini
[Unit]
Description=AI-PR Daemon
After=network.target

[Service]
Type=simple
User=zhaochaoqun
ExecStart=/home/zhaochaoqun/.local/bin/ai-pr daemon start --foreground
Restart=always
RestartSec=10
Environment=GITHUB_TOKEN=<token>
Environment=SLACK_BOT_TOKEN=<token>

[Install]
WantedBy=multi-user.target
```

### 11.3 Docker (可选)

```dockerfile
FROM python:3.12-slim

# 安装 uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

# 安装 Claude Code CLI
RUN npm install -g @anthropic-ai/claude-code

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen

COPY src/ ./src/

CMD ["uv", "run", "ai-pr", "daemon", "start", "--foreground"]
```

---

## 12. 日志与可观测性

### 12.1 结构化日志

```python
import structlog

logger = structlog.get_logger()

# 使用示例
logger.info("comment_processed",
    pr_number=123,
    comment_id=456,
    author="gemini-code-assist[bot]",
    author_type="bot",
    classification="fixable",
    action="fixed",
    commit_sha="abc123",
)
```

### 12.2 日志格式

```
2026-03-13T02:15:30Z [INFO] comment_processed pr_number=123 comment_id=456 author=gemini-code-assist[bot] author_type=bot classification=fixable action=fixed commit_sha=abc123
2026-03-13T02:15:31Z [INFO] nudge_sent pr_number=124 reviewer=lee-miller slack_user=U01ABCDEF nudge_count=1
2026-03-13T02:16:00Z [WARN] bot_diverging pr_number=123 bot=codecov[bot] round=3 prev_count=2 curr_count=4
```

---

## 13. 测试策略

| 层级 | 测试内容 | 工具 |
|------|----------|------|
| **单元测试** | Comment 分类、Bot 识别、安全检查、模板渲染 | pytest + pytest-asyncio |
| **集成测试** | GitHub API 调用（Mock）、数据库操作、Git 操作 | pytest + respx (HTTP mock) |
| **端到端测试** | 完整流程：comment → fix → push → reply | 使用测试仓库的真实 PR |

```python
# 单元测试示例
class TestCommentRouter:
    def test_identifies_bot_by_type(self):
        comment = {"user": {"login": "codecov[bot]", "type": "Bot"}}
        router = CommentRouter(...)
        assert router.classify_author(comment) == CommentAuthorType.BOT

    def test_identifies_bot_by_suffix(self):
        comment = {"user": {"login": "gemini-code-assist[bot]", "type": "User"}}
        router = CommentRouter(...)
        assert router.classify_author(comment) == CommentAuthorType.BOT

    def test_identifies_human(self):
        comment = {"user": {"login": "lee-miller", "type": "User"}}
        router = CommentRouter(...)
        assert router.classify_author(comment) == CommentAuthorType.HUMAN


class TestSafetyChecker:
    def test_blocks_env_files(self):
        checker = SafetyChecker(config)
        ok, reason = checker.check([".env.production"], 5)
        assert not ok
        assert ".env" in reason

    def test_allows_normal_changes(self):
        checker = SafetyChecker(config)
        ok, reason = checker.check(["src/app.py"], 50)
        assert ok
```

---

## 14. 关键设计决策记录

| 决策 | 选择 | 原因 |
|------|------|------|
| 为什么用 SQLite 而不是 PostgreSQL | 轻量、零配置、单用户场景 | AI-PR 是个人工具，不需要并发写入和分布式 |
| 为什么用 CLI 而不是 Web UI | 开发者友好、部署简单 | 目标用户是工程师，CLI 更贴合工作流 |
| 为什么 Claude Code 通过 CLI 调用而不是 API | CLI 自带代码编辑能力 | 直接调用 API 需要自行实现文件编辑、代码理解等 |
| 为什么 Digest 用邮件而不是 Slack | 不被消息淹没、天然归档 | Slack 适合即时通知，邮件适合每日摘要 |
| 为什么批处理按文件分组 | 减少 Claude Code 上下文切换 | 同文件的 comments 放一起处理，修复更准确 |
| 为什么 bot 处理需要循环防护 | 避免无限修复循环 | 每次 push 都触发 bot → 可能永远修不完 |
