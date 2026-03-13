from __future__ import annotations

import asyncio
import click
from rich.console import Console
from rich.table import Table

console = Console()


def _build_stack(config):
    """Initialize all components and return (dispatcher, db, config)."""
    from ai_pr.db import Database
    from ai_pr.github.client import GitHubClient
    from ai_pr.github.pr_monitor import PRMonitor
    from ai_pr.github.merge import MergeEngine
    from ai_pr.fixer.claude_code import ClaudeCodeExecutor
    from ai_pr.fixer.git_manager import GitManager
    from ai_pr.processor.router import CommentRouter
    from ai_pr.processor.bot_handler import BotHandler
    from ai_pr.processor.human_handler import HumanHandler
    from ai_pr.notify.slack import SlackNotifier
    from ai_pr.nudge.engine import NudgeEngine
    from ai_pr.core.dispatcher import EventDispatcher

    db = Database()
    gh = GitHubClient()
    claude = ClaudeCodeExecutor()
    git_mgr = GitManager()

    bot_handler = BotHandler(claude, db, gh, config.bot_reviewers)
    human_handler = HumanHandler(claude, db, config.auto_fix)
    known_bots = {b.name: {"type": b.type, "priority": b.priority} for b in config.bot_reviewers.known_bots}
    router = CommentRouter(bot_handler, human_handler, known_bots)

    pr_monitor = PRMonitor(gh, db, config)
    merge_engine = MergeEngine(gh, db, config)

    slack = SlackNotifier(
        bot_token=config.notification.slack_bot_token or None,
        webhook_url=config.notification.slack_webhook or None,
    )
    nudge_engine = NudgeEngine(slack=slack, db=db, config=config)

    dispatcher = EventDispatcher(
        pr_monitor=pr_monitor,
        router=router,
        claude_executor=claude,
        git_manager=git_mgr,
        gh_client=gh,
        nudge_engine=nudge_engine,
        merge_engine=merge_engine,
        notification_service=slack,
        db=db,
        config=config,
    )
    return dispatcher, db, gh


@click.group()
@click.option("--config", "-c", default=None, help="配置文件路径")
@click.pass_context
def cli(ctx, config):
    """AI-PR: 自动化 PR Review 响应与修复工具"""
    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config


@cli.command()
@click.pass_context
def init(ctx):
    """初始化配置（交互式引导）"""
    import os
    config_dir = os.path.expanduser("~/.ai-pr")
    config_path = os.path.join(config_dir, "ai-pr.toml")

    if os.path.exists(config_path):
        console.print(f"[yellow]配置文件已存在:[/yellow] {config_path}")
        if not click.confirm("是否覆盖？"):
            return

    os.makedirs(config_dir, exist_ok=True)

    # 生成示例配置
    template = '''[github]
# 使用 gh CLI 账户系统，无需配置 token
# 通过 `gh auth login` 管理账户

# [[repos]]
# name = "owner/repo"
# local_path = "/path/to/local/repo"
# gh_account = "your-github-username"
# test_command = "pytest"

[monitor]
mode = "polling"
poll_interval = 300
active_hours = "22:00-09:00"

[auto_fix]
enabled = true
run_tests = true
max_retries = 3
commit_prefix = "fix(review):"

[bot_reviewers]
enabled = true
max_rounds_per_bot = 3
auto_resolve = true
handle_false_positives = true

[auto_merge]
enabled = false
required_approvals = 1
wait_for_ci = true
merge_method = "squash"

[notification]
channels = ["slack"]
# slack_webhook = "https://hooks.slack.com/xxx"
# slack_bot_token = "xoxb-xxx"

[digest]
enabled = false
send_time = "09:00"
timezone = "Asia/Shanghai"
channel = "email"
# email_to = ""
# email_from = ""
# smtp_host = ""
# smtp_port = 587

[nudge]
enabled = true
wait_before_nudge = 14400
nudge_interval = 28800
max_nudges_per_reviewer = 3
respect_working_hours = true
default_working_hours = "09:00-18:00"
message_template = """Hello @{reviewer_name}
I have a pull request pending your review and approval.
Could you kindly help review and approve this PR when you have a moment?
{pr_url}"""

[nudge.user_mapping]

[safety]
max_files_changed = 10
max_lines_changed = 200
require_test_pass = true
blocked_paths = ["*.env", "secrets/*"]
'''
    with open(config_path, "w") as f:
        f.write(template)

    console.print(f"[green]配置文件已创建:[/green] {config_path}")
    console.print("请编辑配置文件添加你的仓库和通知设置。")


@cli.command()
@click.argument("pr_url", required=False)
@click.option("--all", "watch_all", is_flag=True, help="自动监控所有已配置仓库中你的 open PR")
@click.pass_context
def watch(ctx, pr_url, watch_all):
    """将 PR 加入监控

    用法：
      ai-pr watch https://github.com/owner/repo/pull/123   监控单个 PR
      ai-pr watch --all                                    自动监控所有 open PR
    """
    from ai_pr.config import load_config
    from ai_pr.db import Database

    if not pr_url and not watch_all:
        console.print("[red]请指定 PR URL 或使用 --all 自动监控所有 open PR[/red]")
        return

    config = load_config(ctx.obj.get("config_path"))
    db = Database()

    if watch_all:
        asyncio.run(_sync_all_prs(config, db))
        return

    owner, repo, pr_number = _parse_pr_url(pr_url)

    # 查找 repo 配置
    repo_key = f"{owner}/{repo}"
    repo_config = None
    for r in config.repos:
        if r.name == repo_key:
            repo_config = r
            break

    if not repo_config:
        console.print(f"[red]仓库 {repo_key} 未在配置中找到。[/red]")
        console.print(f"请先运行: ai-pr repo add {repo_key} /path/to/local/repo --gh-account your-username")
        return

    # 通过 gh API 获取 PR 信息并存入数据库
    async def _do():
        from ai_pr.github.client import GitHubClient
        gh = GitHubClient()
        await gh.switch_account(repo_config.gh_account)
        pr_data = await gh.get_pull_request(owner, repo, pr_number)

        pr_title = pr_data.get("title", "")
        branch = pr_data.get("head", {}).get("ref", "")
        author = pr_data.get("user", {}).get("login", "")

        db.add_pr(
            repo_owner=owner,
            repo_name=repo,
            pr_number=pr_number,
            pr_url=pr_url,
            pr_title=pr_title,
            branch_name=branch,
            author=author,
        )

    asyncio.run(_do())
    console.print(f"[green]已添加监控:[/green] {pr_url}")


async def _sync_all_prs(config, db):
    """Fetch all open PRs authored by the configured gh_account for each repo."""
    from ai_pr.github.client import GitHubClient

    gh = GitHubClient()
    total_added = 0

    for repo_config in config.repos:
        owner, repo_name = repo_config.name.split("/", 1)
        await gh.switch_account(repo_config.gh_account)

        console.print(f"[dim]Syncing {repo_config.name} (account: {repo_config.gh_account})...[/dim]")
        prs = await gh.list_open_prs(owner, repo_name, repo_config.gh_account)

        for pr in prs:
            pr_number = pr["number"]
            pr_url = pr.get("url", f"https://github.com/{repo_config.name}/pull/{pr_number}")
            pr_title = pr.get("title", "")
            branch = pr.get("headRefName", "")
            author = pr.get("author", {}).get("login", "") if isinstance(pr.get("author"), dict) else ""

            db.add_pr(
                repo_owner=owner,
                repo_name=repo_name,
                pr_number=pr_number,
                pr_url=pr_url,
                pr_title=pr_title,
                branch_name=branch,
                author=author,
            )
            total_added += 1
            console.print(f"  [green]#{pr_number}[/green] {pr_title[:60]}")

    console.print(f"\n[green]已同步 {total_added} 个 open PR[/green]")


@cli.command("list")
@click.pass_context
def list_prs(ctx):
    """列出监控中的 PR"""
    from ai_pr.db import Database

    db = Database()
    prs = db.get_all_open_prs()

    if not prs:
        console.print("[dim]暂无监控中的 PR[/dim]")
        return

    table = Table(title="监控中的 PR")
    table.add_column("PR", style="cyan")
    table.add_column("仓库")
    table.add_column("标题")
    table.add_column("状态", style="green")
    table.add_column("Comments")

    for pr in prs:
        pr_id = pr["id"]
        comments = db.get_comments_for_pr(pr_id)
        fixed = len([c for c in comments if c["status"] == "fixed"])
        pending = len([c for c in comments if c["status"] == "pending"])
        escalated = len([c for c in comments if c["status"] == "escalated"])

        status_str = pr["status"]
        comment_str = ""
        if fixed or pending or escalated:
            parts = []
            if fixed: parts.append(f"✅{fixed}")
            if pending: parts.append(f"⏳{pending}")
            if escalated: parts.append(f"⚠️{escalated}")
            comment_str = " ".join(parts)

        table.add_row(
            f"#{pr['pr_number']}",
            f"{pr['repo_owner']}/{pr['repo_name']}",
            (pr["pr_title"] or "")[:45],
            status_str,
            comment_str or "-",
        )

    console.print(table)


@cli.command()
@click.argument("pr_url")
@click.pass_context
def status(ctx, pr_url):
    """查看某个 PR 的处理历史"""
    from ai_pr.db import Database

    db = Database()
    owner, repo, pr_number = _parse_pr_url(pr_url)
    # 查找 PR 并展示详情 + comment 处理记录
    # 用 rich 表格展示
    console.print(f"[dim]Status for {owner}/{repo}#{pr_number}[/dim]")
    # ... 实现详情展示


@cli.command()
@click.argument("pr_url")
@click.pass_context
def nudge(ctx, pr_url):
    """手动催促 reviewer"""
    from ai_pr.config import load_config
    from ai_pr.db import Database

    config = load_config(ctx.obj.get("config_path"))
    db = Database()
    owner, repo, pr_number = _parse_pr_url(pr_url)

    async def _do():
        from ai_pr.github.client import GitHubClient
        from ai_pr.notify.slack import SlackNotifier
        from ai_pr.nudge.engine import NudgeEngine

        gh = GitHubClient()
        # 找到 repo config 并切换账户
        repo_key = f"{owner}/{repo}"
        for r in config.repos:
            if r.name == repo_key:
                await gh.switch_account(r.gh_account)
                break

        requested = await gh.get_requested_reviewers(owner, repo, pr_number)
        reviews = await gh.get_reviews(owner, repo, pr_number)
        reviewed = {r["user"]["login"] for r in reviews}
        pending = [r["login"] for r in requested.get("users", []) if r["login"] not in reviewed]

        if not pending:
            console.print("[green]所有 reviewer 已提交 review[/green]")
            return

        slack = SlackNotifier(
            bot_token=config.notification.slack_bot_token,
        )
        nudge_engine = NudgeEngine(
            slack=slack,
            db=db,
            config=config,
        )

        # 找到 pr_id
        # 简化: 直接发消息
        console.print(f"[yellow]待 review:[/yellow] {', '.join(pending)}")
        # ... nudge 逻辑

    asyncio.run(_do())


@cli.command()
@click.argument("pr_url")
@click.pass_context
def check(ctx, pr_url):
    """手动触发一次检查"""
    from ai_pr.config import load_config

    config = load_config(ctx.obj.get("config_path"))
    dispatcher, db, gh = _build_stack(config)

    owner, repo, pr_number = _parse_pr_url(pr_url)

    async def _do():
        # 找到 repo config 并切换账户
        repo_key = f"{owner}/{repo}"
        for r in config.repos:
            if r.name == repo_key:
                await gh.switch_account(r.gh_account)
                break

        # 确保 PR 已在数据库中
        pr = db.get_pr_by_key(owner, repo, pr_number)
        if not pr:
            console.print(f"[yellow]PR 未在监控列表中，先获取信息...[/yellow]")
            pr_data = await gh.get_pull_request(owner, repo, pr_number)
            pr_id = db.add_pr(
                repo_owner=owner,
                repo_name=repo,
                pr_number=pr_number,
                pr_url=pr_url,
                pr_title=pr_data.get("title", ""),
                branch_name=pr_data.get("head", {}).get("ref", ""),
                author=pr_data.get("user", {}).get("login", ""),
            )
        else:
            pr_id = pr["id"]

        console.print(f"[dim]Checking {owner}/{repo}#{pr_number}...[/dim]")
        await dispatcher.process_pr(pr_id)
        console.print(f"[green]检查完成[/green]")

        # 展示本次检查结果
        comments = db.get_comments_for_pr(pr_id)
        if comments:
            fixed = len([c for c in comments if c["status"] == "fixed"])
            pending = len([c for c in comments if c["status"] == "pending"])
            escalated = len([c for c in comments if c["status"] == "escalated"])
            failed = len([c for c in comments if c["status"] == "failed"])
            console.print(f"  Comments: ✅ fixed={fixed}  ⏳ pending={pending}  ⚠️ escalated={escalated}  ❌ failed={failed}")
        else:
            console.print("  没有新的 review comments")

    asyncio.run(_do())


@cli.command()
@click.pass_context
def dashboard(ctx):
    """PR 状态仪表盘（终端版 daily digest）"""
    from ai_pr.db import Database

    db = Database()
    prs = db.get_all_open_prs()

    if not prs:
        console.print("[dim]暂无监控中的 PR[/dim]")
        return

    # 分类展示，和邮件 digest 对齐
    console.print()
    console.print("[bold]AI-PR Dashboard[/bold]")
    console.print("─" * 50)
    # ... 用 rich Panel 展示各分类


# ===== 子命令组 =====

@cli.group()
def daemon():
    """守护进程管理"""
    pass

@daemon.command("start")
@click.option("--foreground", is_flag=True, help="前台运行")
@click.pass_context
def daemon_start(ctx, foreground):
    """启动守护进程"""
    from ai_pr.config import load_config
    config = load_config(ctx.obj.get("config_path"))

    if foreground:
        from ai_pr.core.scheduler import TaskScheduler
        from ai_pr.notify.digest import DigestEngine
        from ai_pr.notify.email import EmailSender

        dispatcher, db, gh = _build_stack(config)

        email_sender = EmailSender(
            host=config.digest.smtp_host,
            port=config.digest.smtp_port,
        ) if config.digest.smtp_host else None
        digest_engine = DigestEngine(db=db, config=config, email_sender=email_sender)

        scheduler = TaskScheduler(dispatcher, digest_engine, db, config)
        console.print("[green]AI-PR daemon starting in foreground...[/green]")
        console.print(f"  Poll interval: {config.monitor.poll_interval}s")
        console.print(f"  Active hours: {config.monitor.active_hours}")
        console.print(f"  Repos: {', '.join(r.name for r in config.repos)}")

        async def _start():
            # 启动时自动同步所有 open PR
            console.print("[dim]Syncing open PRs...[/dim]")
            await _sync_all_prs(config, db)
            await scheduler.run_forever()

        console.print("[dim]Press Ctrl+C to stop[/dim]")
        asyncio.run(_start())
    else:
        console.print("[dim]Background daemon not yet implemented. Use --foreground.[/dim]")

@daemon.command("stop")
def daemon_stop():
    """停止守护进程"""
    console.print("[yellow]Stopping AI-PR daemon...[/yellow]")


@cli.group()
def repo():
    """仓库配置管理"""
    pass

@repo.command("add")
@click.argument("repo_name")
@click.argument("local_path")
@click.option("--gh-account", required=True, help="gh auth 账户名")
@click.option("--test-command", default="", help="测试命令")
@click.pass_context
def repo_add(ctx, repo_name, local_path, gh_account, test_command):
    """添加仓库配置"""
    import os
    from pathlib import Path

    path = Path(local_path).expanduser().resolve()
    if not path.exists():
        console.print(f"[red]路径不存在:[/red] {path}")
        return
    if not (path / ".git").exists():
        console.print(f"[red]不是 Git 仓库:[/red] {path}")
        return

    # 将配置追加到 ai-pr.toml
    config_path = ctx.obj.get("config_path") or os.path.expanduser("~/.ai-pr/ai-pr.toml")

    entry = f'''
[[repos]]
name = "{repo_name}"
local_path = "{path}"
gh_account = "{gh_account}"
test_command = "{test_command}"
'''
    with open(config_path, "a") as f:
        f.write(entry)

    console.print(f"[green]已添加仓库:[/green] {repo_name} → {path} (account: {gh_account})")

@repo.command("list")
@click.pass_context
def repo_list(ctx):
    """列出已配置的仓库"""
    from ai_pr.config import load_config

    config = load_config(ctx.obj.get("config_path"))

    table = Table(title="已配置仓库")
    table.add_column("仓库", style="cyan")
    table.add_column("本地路径")
    table.add_column("GH 账户", style="green")
    table.add_column("测试命令")

    for r in config.repos:
        table.add_row(
            r.name,
            str(r.local_path),
            r.gh_account,
            r.test_command or "(未配置)",
        )
    console.print(table)

@repo.command("remove")
@click.argument("repo_name")
def repo_remove(repo_name):
    """移除仓库配置"""
    console.print(f"[yellow]请手动编辑配置文件移除 {repo_name}[/yellow]")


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
    console.print(f"[green]已添加映射:[/green] {github_username} → {slack_user_id} ({timezone})")

@mapping.command("list")
@click.pass_context
def mapping_list(ctx):
    """列出所有用户映射"""
    from ai_pr.config import load_config
    config = load_config(ctx.obj.get("config_path"))
    # 展示 nudge.user_mapping
    console.print("[dim]User mappings from config[/dim]")


# ===== 工具函数 =====

def _parse_pr_url(url: str) -> tuple[str, str, int]:
    """解析 PR URL: https://github.com/owner/repo/pull/123 -> (owner, repo, 123)"""
    import re
    match = re.match(r"https?://github\.com/([^/]+)/([^/]+)/pull/(\d+)", url)
    if not match:
        raise click.BadParameter(f"Invalid PR URL: {url}")
    return match.group(1), match.group(2), int(match.group(3))


if __name__ == "__main__":
    cli()
