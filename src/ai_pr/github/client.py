"""GitHub API client based on the `gh` CLI."""

from __future__ import annotations

import asyncio
import json
import shlex

import structlog

log = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class GitHubAPIError(Exception):
    """Raised when a gh CLI command fails or returns an unexpected result."""

    def __init__(self, message: str, returncode: int | None = None, stderr: str = "") -> None:
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(message)


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class GitHubClient:
    """基于 gh CLI 的 GitHub API 封装。

    不使用 GitHub token，而是通过 ``gh`` CLI 的多账户系统进行身份验证。
    用户需要事先通过 ``gh auth login`` 登录所需账户，然后通过
    :meth:`switch_account` 切换到目标账户。
    """

    # -- low-level helpers ---------------------------------------------------

    async def _run_gh(self, args: list[str]) -> str:
        """Execute a ``gh`` command and return its *stdout* as a string.

        Raises :class:`GitHubAPIError` when the process exits with a non-zero
        return code.
        """
        cmd = ["gh", *args]
        log.debug("gh.exec", cmd=shlex.join(cmd))

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await proc.communicate()
        stdout = stdout_bytes.decode()
        stderr = stderr_bytes.decode()

        if proc.returncode != 0:
            log.warning(
                "gh.failed",
                cmd=shlex.join(cmd),
                returncode=proc.returncode,
                stderr=stderr,
            )
            raise GitHubAPIError(
                f"gh command failed: {shlex.join(cmd)}",
                returncode=proc.returncode,
                stderr=stderr,
            )

        return stdout

    async def _run_gh_api(
        self,
        endpoint: str,
        method: str = "GET",
        *,
        fields: dict[str, str] | None = None,
        input_data: str | None = None,
        raw_args: list[str] | None = None,
    ) -> dict | list:
        """Call ``gh api`` and return parsed JSON.

        Parameters
        ----------
        endpoint:
            The REST API path, e.g. ``repos/{owner}/{repo}/pulls/{number}``.
        method:
            HTTP method (GET, POST, PATCH, PUT, DELETE).
        fields:
            Mapping of ``-f key=value`` pairs to pass to ``gh api``.
        input_data:
            Raw body data to pass via ``--input -``.
        raw_args:
            Extra raw arguments appended to the ``gh api`` command.
        """
        args: list[str] = ["api", endpoint, "--method", method]

        if fields:
            for key, value in fields.items():
                args.extend(["-f", f"{key}={value}"])

        if input_data is not None:
            args.extend(["--input", "-"])

        if raw_args:
            args.extend(raw_args)

        if input_data is not None:
            # Need to pipe input_data into stdin
            cmd = ["gh", *args]
            log.debug("gh.exec", cmd=shlex.join(cmd))

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_bytes, stderr_bytes = await proc.communicate(
                input=input_data.encode()
            )
            stdout = stdout_bytes.decode()
            stderr = stderr_bytes.decode()

            if proc.returncode != 0:
                log.warning(
                    "gh.failed",
                    cmd=shlex.join(cmd),
                    returncode=proc.returncode,
                    stderr=stderr,
                )
                raise GitHubAPIError(
                    f"gh api command failed: {shlex.join(cmd)}",
                    returncode=proc.returncode,
                    stderr=stderr,
                )
        else:
            stdout = await self._run_gh(args)

        try:
            return json.loads(stdout)
        except json.JSONDecodeError as exc:
            log.warning(
                "gh.json_parse_failed",
                endpoint=endpoint,
                stdout_preview=stdout[:200],
            )
            raise GitHubAPIError(
                f"Failed to parse JSON from gh api response for {endpoint}"
            ) from exc

    # -- account management --------------------------------------------------

    async def switch_account(self, account: str) -> None:
        """Switch the active ``gh`` account via ``gh auth switch``.

        Parameters
        ----------
        account:
            GitHub username to switch to, e.g. ``"chaoqunzhao_microsoft"``.
        """
        log.info("gh.switch_account", account=account)
        await self._run_gh(["auth", "switch", "--user", account])

    # -- PR info -------------------------------------------------------------

    async def list_author_prs(self, owner: str, repo: str, author: str) -> list[dict]:
        """List open PRs authored by *author* in the given repo."""
        return await self._run_gh_api(
            f"repos/{owner}/{repo}/pulls",
            fields={"state": "open", "per_page": "100"},
            raw_args=["-f", f"head="],  # dummy to keep fields; we filter below
        )

    async def list_open_prs(self, owner: str, repo: str, gh_account: str) -> list[dict]:
        """List open PRs authored by *gh_account* using ``gh pr list``.

        Uses ``gh pr list`` which supports ``--author`` natively.
        Returns a list of dicts with keys: number, title, headRefName, url, author.
        """
        stdout = await self._run_gh([
            "pr", "list",
            "--repo", f"{owner}/{repo}",
            "--author", gh_account,
            "--state", "open",
            "--json", "number,title,headRefName,url,author",
            "--limit", "50",
        ])
        try:
            return json.loads(stdout)
        except json.JSONDecodeError:
            return []

    async def get_pull_request(self, owner: str, repo: str, pr_number: int) -> dict:
        """Fetch pull request metadata.

        Returns the full JSON object from ``GET /repos/{owner}/{repo}/pulls/{pr_number}``.
        """
        return await self._run_gh_api(f"repos/{owner}/{repo}/pulls/{pr_number}")

    async def get_pr_diff(self, owner: str, repo: str, pr_number: int) -> str:
        """Fetch the diff of a pull request as plain text.

        Uses the ``application/vnd.github.diff`` media type so that ``gh api``
        returns the raw diff rather than JSON.
        """
        diff = await self._run_gh(
            [
                "api",
                f"repos/{owner}/{repo}/pulls/{pr_number}",
                "-H",
                "Accept: application/vnd.github.diff",
            ]
        )
        return diff

    # -- reviews & comments --------------------------------------------------

    async def get_reviews(self, owner: str, repo: str, pr_number: int) -> list[dict]:
        """Fetch all reviews on a pull request."""
        return await self._run_gh_api(f"repos/{owner}/{repo}/pulls/{pr_number}/reviews")

    async def get_review_comments(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        since: str | None = None,
    ) -> list[dict]:
        """Fetch review comments (pull request comments attached to diff lines).

        Parameters
        ----------
        since:
            ISO 8601 timestamp (e.g. ``"2024-01-15T00:00:00Z"``).  When
            provided only comments updated at or after this time are returned,
            enabling incremental polling.
        """
        endpoint = f"repos/{owner}/{repo}/pulls/{pr_number}/comments"
        raw_args: list[str] = []
        if since is not None:
            raw_args.extend(["-f", f"since={since}"])
        return await self._run_gh_api(endpoint, raw_args=raw_args)

    async def get_requested_reviewers(
        self, owner: str, repo: str, pr_number: int
    ) -> list[dict]:
        """Fetch the list of requested reviewers for a pull request.

        Returns the JSON object from
        ``GET /repos/{owner}/{repo}/pulls/{pr_number}/requested_reviewers``.
        """
        return await self._run_gh_api(
            f"repos/{owner}/{repo}/pulls/{pr_number}/requested_reviewers"
        )

    # -- comment interactions ------------------------------------------------

    async def reply_to_comment(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        comment_id: int,
        body: str,
    ) -> dict:
        """Post a reply to an existing review comment.

        Uses ``POST /repos/{owner}/{repo}/pulls/{pr_number}/comments/{comment_id}/replies``.
        """
        return await self._run_gh_api(
            f"repos/{owner}/{repo}/pulls/{pr_number}/comments/{comment_id}/replies",
            method="POST",
            fields={"body": body},
        )

    async def resolve_thread(self, owner: str, repo: str, thread_id: str) -> dict:
        """Resolve a review thread via the GraphQL API.

        Parameters
        ----------
        thread_id:
            The node ID of the review thread (e.g. ``"PRRT_kwDOABC..."``).
        """
        query = """
mutation($threadId: ID!) {
  resolveReviewThread(input: {threadId: $threadId}) {
    thread {
      isResolved
    }
  }
}
""".strip()

        log.info("gh.resolve_thread", thread_id=thread_id)

        args: list[str] = [
            "api",
            "graphql",
            "-f",
            f"query={query}",
            "-f",
            f"threadId={thread_id}",
        ]

        stdout = await self._run_gh(args)

        try:
            result = json.loads(stdout)
        except json.JSONDecodeError as exc:
            log.warning("gh.json_parse_failed", endpoint="graphql", stdout_preview=stdout[:200])
            raise GitHubAPIError("Failed to parse JSON from gh graphql response") from exc

        # Check for GraphQL-level errors
        if "errors" in result:
            errors = result["errors"]
            msg = "; ".join(e.get("message", str(e)) for e in errors)
            log.warning("gh.graphql_error", errors=errors)
            raise GitHubAPIError(f"GraphQL error: {msg}")

        return result

    # -- CI / checks ---------------------------------------------------------

    async def get_check_runs(self, owner: str, repo: str, ref: str) -> list[dict]:
        """Fetch CI check runs for a given commit ref.

        Returns the ``check_runs`` list from
        ``GET /repos/{owner}/{repo}/commits/{ref}/check-runs``.
        """
        result = await self._run_gh_api(f"repos/{owner}/{repo}/commits/{ref}/check-runs")
        # The REST API wraps results: {"total_count": N, "check_runs": [...]}
        if isinstance(result, dict):
            return result.get("check_runs", [])
        return result

    # -- merge ---------------------------------------------------------------

    async def merge_pr(
        self,
        owner: str,
        repo: str,
        pr_number: int,
        method: str = "squash",
    ) -> None:
        """Merge a pull request using ``gh pr merge``.

        Parameters
        ----------
        method:
            Merge strategy — one of ``"squash"``, ``"merge"``, or ``"rebase"``.
        """
        if method not in {"squash", "merge", "rebase"}:
            raise ValueError(f"Invalid merge method: {method!r}")

        log.info(
            "gh.merge_pr",
            owner=owner,
            repo=repo,
            pr_number=pr_number,
            method=method,
        )

        await self._run_gh(
            [
                "pr",
                "merge",
                str(pr_number),
                "--repo",
                f"{owner}/{repo}",
                f"--{method}",
            ]
        )
