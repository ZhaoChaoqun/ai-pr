"""Claude Code CLI wrapper for AI-PR.

Provides :class:`ClaudeCodeExecutor` which shells out to the ``claude`` CLI
in JSON mode, parses the response, and exposes high-level helpers for
comment classification, fixing, and false-positive explanation.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import structlog

logger = structlog.get_logger()

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ClaudeCodeError(Exception):
    """Raised when the Claude Code CLI invocation fails."""


# ---------------------------------------------------------------------------
# Read-only tool whitelist
# ---------------------------------------------------------------------------

_READ_ONLY_TOOLS = ["Read", "Glob", "Grep"]

# ---------------------------------------------------------------------------
# Prompt templates
# ---------------------------------------------------------------------------

_FIX_COMMENT_PROMPT = """\
You are an AI assistant that fixes PR review comments by making minimal, \
targeted code changes.

## Context
- PR: {pr_title} (#{pr_number})
- Repository: {repo_full_name}
- Review comment author: {comment_author} ({comment_author_type} reviewer)
{file_context}\
{diff_context}\

## Review Comment
{comment_body}

## Instructions
1. Read the relevant file(s) to understand the full context.
2. Make the **minimal** change to address the reviewer's feedback.
3. If the comment asks for tests, add or modify tests accordingly.
4. Do NOT make changes beyond what the reviewer requested.
5. Do NOT add unnecessary comments, docstrings, or refactoring.
6. Do NOT over-engineer the solution.
"""

_CLASSIFY_COMMENT_PROMPT = """\
Analyze the following PR review comment and classify it into exactly one of \
the categories listed below.

## Comment Information
- Author: {comment_author}{bot_indicator}
{file_context}\
{diff_context}\

## Comment Body
{comment_body}

## Classification Categories
- **fixable**: A concrete, actionable code change suggestion that can be \
automatically applied (e.g. rename variable, add error handling, fix typo, \
add type annotation, adjust formatting, add a missing test).
- **needs_human**: Requires architectural or design decisions, is ambiguous, \
or needs product/requirements clarification.
- **false_positive**: The suggestion is factually incorrect or based on a \
misunderstanding of the code.
- **not_applicable**: The suggestion is valid in general but does not apply \
to this specific project or context.
- **informational**: Purely informational (e.g. metrics, status report, \
praise) with no action required.

## Response Format
Respond with ONLY a JSON object (no markdown fences):
{{"classification": "<one of the five values above>", "reason": "<one-line explanation>"}}
"""

_EXPLAIN_FALSE_POSITIVE_PROMPT = """\
A reviewer left a comment on a pull request that has been determined to be a \
false positive.

## Original Comment
{comment_body}

{file_context}\

## Reason It Is a False Positive
{reason}

## Instructions
Write a brief, polite, and professional reply (2-4 sentences) explaining why \
this suggestion does not apply. Be respectful and factual. Do not use \
markdown headings. Respond with ONLY the reply text, nothing else.
"""


# ---------------------------------------------------------------------------
# ClaudeCodeExecutor
# ---------------------------------------------------------------------------


class ClaudeCodeExecutor:
    """Claude Code CLI invocation wrapper.

    Shells out to ``claude -p --output-format json`` and returns the text
    result.  Supports read-only mode, tool whitelisting, and configurable
    timeouts.
    """

    # ------------------------------------------------------------------
    # Core runner
    # ------------------------------------------------------------------

    async def run(
        self,
        prompt: str,
        cwd: Path | None = None,
        read_only: bool = False,
        allowed_tools: list[str] | None = None,
        timeout: int = 300,
    ) -> str:
        """Invoke the ``claude`` CLI and return its text output.

        Parameters
        ----------
        prompt:
            The prompt text sent to Claude via *stdin*.
        cwd:
            Working directory for the subprocess.  ``None`` uses the
            current process working directory.
        read_only:
            When ``True`` only Read / Glob / Grep tools are permitted.
            This takes precedence over *allowed_tools*.
        allowed_tools:
            Explicit list of tool names passed via ``--allowedTools``.
            Ignored when *read_only* is ``True``.
        timeout:
            Maximum wall-clock seconds before the process is killed.

        Returns
        -------
        str
            The text content produced by Claude.

        Raises
        ------
        ClaudeCodeError
            On non-zero exit, JSON parse failure, or timeout.
        """
        cmd: list[str] = ["claude", "-p", "--output-format", "json"]

        # Determine effective tool list.
        effective_tools = _READ_ONLY_TOOLS if read_only else allowed_tools
        if effective_tools:
            for tool in effective_tools:
                cmd.extend(["--allowedTools", tool])

        log = logger.bind(
            cwd=str(cwd) if cwd else None,
            read_only=read_only,
            timeout=timeout,
        )
        log.debug("claude_code_run_start", prompt_length=len(prompt))

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=cwd,
            )

            stdout, stderr = await asyncio.wait_for(
                proc.communicate(input=prompt.encode()),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            log.error("claude_code_timeout", timeout=timeout)
            raise ClaudeCodeError(
                f"Claude Code timed out after {timeout}s"
            ) from None
        except OSError as exc:
            log.error("claude_code_spawn_error", error=str(exc))
            raise ClaudeCodeError(
                f"Failed to spawn claude CLI: {exc}"
            ) from exc

        if proc.returncode != 0:
            stderr_text = stderr.decode(errors="replace").strip()
            log.error(
                "claude_code_nonzero_exit",
                returncode=proc.returncode,
                stderr=stderr_text,
            )
            raise ClaudeCodeError(
                f"Claude Code exited with code {proc.returncode}: {stderr_text}"
            )

        stdout_text = stdout.decode(errors="replace")
        try:
            output = json.loads(stdout_text)
        except json.JSONDecodeError as exc:
            log.error("claude_code_json_parse_error", raw=stdout_text[:500])
            raise ClaudeCodeError(
                f"Failed to parse Claude Code JSON output: {exc}"
            ) from exc

        result_text: str = output.get("result", "")
        log.info(
            "claude_code_run_complete",
            result_length=len(result_text),
            cost=output.get("cost"),
            duration_ms=output.get("duration_ms"),
        )
        return result_text

    # ------------------------------------------------------------------
    # fix_comment
    # ------------------------------------------------------------------

    async def fix_comment(
        self,
        repo_dir: Path,
        comment_author: str,
        comment_author_type: str,
        comment_body: str,
        file_path: str | None,
        line_number: int | None,
        diff_hunk: str | None,
        pr_title: str,
        pr_number: int,
        repo_full_name: str,
    ) -> dict:
        """Ask Claude Code to fix a review comment.

        Returns
        -------
        dict
            ``{"success": bool, "output": str, "error": str | None}``
        """
        file_context = ""
        if file_path:
            file_context = f"- File: {file_path}"
            if line_number is not None:
                file_context += f", Line: {line_number}"
            file_context += "\n"

        diff_context = ""
        if diff_hunk:
            diff_context = f"\n## Diff Context\n```\n{diff_hunk}\n```\n"

        prompt = _FIX_COMMENT_PROMPT.format(
            pr_title=pr_title,
            pr_number=pr_number,
            repo_full_name=repo_full_name,
            comment_author=comment_author,
            comment_author_type=comment_author_type,
            comment_body=comment_body,
            file_context=file_context,
            diff_context=diff_context,
        )

        log = logger.bind(
            pr_number=pr_number,
            repo=repo_full_name,
            comment_author=comment_author,
            file_path=file_path,
        )
        log.info("fix_comment_start")

        try:
            output = await self.run(
                prompt,
                cwd=repo_dir,
                allowed_tools=[
                    "Read", "Edit", "Write", "Glob", "Grep", "Bash",
                ],
            )
            log.info("fix_comment_success")
            return {"success": True, "output": output, "error": None}
        except ClaudeCodeError as exc:
            log.error("fix_comment_failed", error=str(exc))
            return {"success": False, "output": "", "error": str(exc)}

    # ------------------------------------------------------------------
    # classify_comment
    # ------------------------------------------------------------------

    async def classify_comment(
        self,
        comment_body: str,
        comment_author: str,
        file_path: str | None,
        line_number: int | None,
        diff_hunk: str | None,
        is_bot: bool,
    ) -> dict:
        """Classify a review comment for auto-fix eligibility.

        Returns
        -------
        dict
            ``{"classification": str, "reason": str}``
            where *classification* is one of ``"fixable"``,
            ``"needs_human"``, ``"false_positive"``, ``"not_applicable"``,
            ``"informational"``.
        """
        bot_indicator = " (bot)" if is_bot else ""

        file_context = ""
        if file_path:
            file_context = f"- File: {file_path}"
            if line_number is not None:
                file_context += f", Line: {line_number}"
            file_context += "\n"

        diff_context = ""
        if diff_hunk:
            diff_context = f"\n## Diff Context\n```\n{diff_hunk}\n```\n"

        prompt = _CLASSIFY_COMMENT_PROMPT.format(
            comment_author=comment_author,
            bot_indicator=bot_indicator,
            comment_body=comment_body,
            file_context=file_context,
            diff_context=diff_context,
        )

        log = logger.bind(
            comment_author=comment_author,
            is_bot=is_bot,
            file_path=file_path,
        )
        log.info("classify_comment_start")

        valid_classifications = {
            "fixable",
            "needs_human",
            "false_positive",
            "not_applicable",
            "informational",
        }

        try:
            raw = await self.run(prompt, read_only=True)
            parsed = json.loads(raw)
            classification = parsed.get("classification", "needs_human")
            reason = parsed.get("reason", "")

            if classification not in valid_classifications:
                log.warning(
                    "classify_comment_invalid_value",
                    raw_classification=classification,
                )
                classification = "needs_human"
                reason = reason or f"Unrecognized classification: {classification}"

            log.info(
                "classify_comment_complete",
                classification=classification,
                reason=reason,
            )
            return {"classification": classification, "reason": reason}

        except (ClaudeCodeError, json.JSONDecodeError) as exc:
            log.error("classify_comment_failed", error=str(exc))
            return {
                "classification": "needs_human",
                "reason": f"Classification failed: {exc}",
            }

    # ------------------------------------------------------------------
    # explain_false_positive
    # ------------------------------------------------------------------

    async def explain_false_positive(
        self,
        comment_body: str,
        file_path: str | None,
        reason: str,
    ) -> str:
        """Generate a polite reply for a false-positive review comment.

        Parameters
        ----------
        comment_body:
            The original review comment text.
        file_path:
            Optional file path associated with the comment.
        reason:
            Why the comment is considered a false positive.

        Returns
        -------
        str
            A reply message suitable for posting on the PR.
        """
        file_context = ""
        if file_path:
            file_context = f"## File\n{file_path}\n\n"

        prompt = _EXPLAIN_FALSE_POSITIVE_PROMPT.format(
            comment_body=comment_body,
            file_context=file_context,
            reason=reason,
        )

        log = logger.bind(file_path=file_path)
        log.info("explain_false_positive_start")

        try:
            reply = await self.run(prompt, read_only=True)
            log.info("explain_false_positive_complete", reply_length=len(reply))
            return reply.strip()
        except ClaudeCodeError as exc:
            log.error("explain_false_positive_failed", error=str(exc))
            return (
                "Thank you for the review comment. After analysis, we believe "
                "this suggestion may not apply in this context. We will take "
                "another look if needed."
            )
