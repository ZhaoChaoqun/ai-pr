"""Test execution runner.

Executes test commands inside a repository directory and reports results.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)


class TestRunner:
    """Test execution runner."""

    async def run_tests(
        self,
        repo_dir: Path,
        test_command: str,
        timeout: int = 300,
    ) -> tuple[bool, str]:
        """Run *test_command* inside *repo_dir* and return the result.

        The command is executed via the system shell so that pipes,
        ``&&`` chains, and other shell constructs work correctly.

        Returns:
            A ``(passed, output)`` tuple.  *passed* is ``True`` when the
            command exits with code 0.  On timeout, returns
            ``(False, "Test timed out")``.
        """
        logger.info("run_tests", repo_dir=str(repo_dir), command=test_command, timeout=timeout)

        process = await asyncio.create_subprocess_shell(
            test_command,
            cwd=repo_dir,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            logger.warning("test_timed_out", repo_dir=str(repo_dir), timeout=timeout)
            return False, "Test timed out"

        output = stdout.decode()
        passed = process.returncode == 0

        logger.info(
            "test_finished",
            passed=passed,
            returncode=process.returncode,
            output_length=len(output),
        )

        return passed, output
