"""Git operations manager.

Uses the user's existing local repository directory (no automatic cloning)
and switches GitHub CLI accounts via ``gh auth switch``.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class GitError(Exception):
    """Raised when a git / gh CLI operation fails."""


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------


class GitManager:
    """Git operations manager."""

    # -- public API ---------------------------------------------------------

    async def ensure_repo(
        self,
        local_path: str,
        branch_name: str,
        gh_account: str,
    ) -> Path:
        """Prepare the local repository for work on *branch_name*.

        1. Verify *local_path* exists and is a git repository.
        2. Switch the active ``gh`` account to *gh_account*.
        3. Fetch, checkout, and pull the target branch.

        Returns the validated :class:`~pathlib.Path` of the repo directory.
        """
        repo_dir = Path(local_path)

        if not repo_dir.exists():
            raise GitError(f"Local path does not exist: {repo_dir}")
        if not (repo_dir / ".git").exists():
            raise GitError(f"Not a git repository: {repo_dir}")

        logger.info(
            "ensure_repo",
            local_path=str(repo_dir),
            branch=branch_name,
            gh_account=gh_account,
        )

        # Switch gh account
        await self._run_command(
            ["gh", "auth", "switch", "--user", gh_account],
            cwd=repo_dir,
        )

        # Fetch, checkout, pull
        await self._run_git(["fetch", "origin"], cwd=repo_dir)
        await self._run_git(["checkout", branch_name], cwd=repo_dir)
        await self._run_git(["pull", "origin", branch_name], cwd=repo_dir)

        return repo_dir

    async def commit_and_push(
        self,
        repo_dir: Path,
        message: str,
        branch_name: str,
    ) -> str:
        """Stage all changes, commit, push, and return the commit SHA."""
        await self._run_git(["add", "-A"], cwd=repo_dir)
        await self._run_git(["commit", "-m", message], cwd=repo_dir)

        sha = (await self._run_git(["rev-parse", "HEAD"], cwd=repo_dir)).strip()

        await self._run_git(["push", "origin", branch_name], cwd=repo_dir)

        logger.info("commit_and_push", sha=sha, branch=branch_name)
        return sha

    async def get_changed_files(self, repo_dir: Path) -> list[str]:
        """Return the list of files changed in the last commit."""
        output = await self._run_git(["diff", "--name-only", "HEAD~1"], cwd=repo_dir)
        return [f for f in output.strip().splitlines() if f]

    async def count_changed_lines(self, repo_dir: Path) -> int:
        """Return the total number of lines changed in the last commit."""
        output = await self._run_git(["diff", "--stat", "HEAD~1"], cwd=repo_dir)
        # The last line of ``git diff --stat`` looks like:
        #   3 files changed, 10 insertions(+), 2 deletions(-)
        total = 0
        for match in re.finditer(r"(\d+) insertions?\(\+\)", output):
            total += int(match.group(1))
        for match in re.finditer(r"(\d+) deletions?\(-\)", output):
            total += int(match.group(1))
        return total

    async def reset_changes(self, repo_dir: Path) -> None:
        """Discard all local modifications and untracked files."""
        await self._run_git(["checkout", "."], cwd=repo_dir)
        await self._run_git(["clean", "-fd"], cwd=repo_dir)

    async def get_diff(self, repo_dir: Path) -> str:
        """Return the current unstaged diff."""
        return await self._run_git(["diff"], cwd=repo_dir)

    # -- internal helpers ---------------------------------------------------

    async def _run_git(self, args: list[str], cwd: Path) -> str:
        """Run a ``git`` sub-command asynchronously."""
        return await self._run_command(["git", *args], cwd=cwd)

    async def _run_command(self, cmd: list[str], cwd: Path | None = None) -> str:
        """Execute an arbitrary command and return its stdout.

        Raises :class:`GitError` on non-zero exit codes.
        """
        logger.debug("run_command", cmd=cmd, cwd=str(cwd))

        process = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()

        stdout_text = stdout.decode()
        stderr_text = stderr.decode()

        if process.returncode != 0:
            logger.error(
                "command_failed",
                cmd=cmd,
                returncode=process.returncode,
                stderr=stderr_text,
            )
            raise GitError(
                f"Command {cmd!r} failed (rc={process.returncode}): {stderr_text}"
            )

        return stdout_text
