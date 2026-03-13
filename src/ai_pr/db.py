"""SQLite database layer for AI-PR state management."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# SQL constants
# ---------------------------------------------------------------------------

_CREATE_TABLES_SQL = """\
CREATE TABLE IF NOT EXISTS watched_prs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_owner      TEXT NOT NULL,
    repo_name       TEXT NOT NULL,
    pr_number       INTEGER NOT NULL,
    pr_url          TEXT NOT NULL,
    pr_title        TEXT NOT NULL,
    branch_name     TEXT NOT NULL,
    author          TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'open',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    last_check_at   TEXT,
    UNIQUE(repo_owner, repo_name, pr_number)
);

CREATE TABLE IF NOT EXISTS comment_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id           INTEGER NOT NULL REFERENCES watched_prs(id),
    comment_id      INTEGER NOT NULL,
    review_id       INTEGER,
    thread_id       TEXT,
    author          TEXT NOT NULL,
    author_type     TEXT NOT NULL,
    bot_name        TEXT,
    body            TEXT NOT NULL,
    file_path       TEXT,
    line_number     INTEGER,
    diff_hunk       TEXT,
    classification  TEXT,
    status          TEXT NOT NULL DEFAULT 'pending',
    fix_commit_sha  TEXT,
    reply_body      TEXT,
    attempt_count   INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    processed_at    TEXT,
    UNIQUE(pr_id, comment_id)
);

CREATE TABLE IF NOT EXISTS bot_rounds (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id           INTEGER NOT NULL REFERENCES watched_prs(id),
    bot_name        TEXT NOT NULL,
    round_number    INTEGER NOT NULL,
    comment_count   INTEGER NOT NULL,
    fixed_count     INTEGER NOT NULL DEFAULT 0,
    commit_sha      TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nudge_records (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id           INTEGER NOT NULL REFERENCES watched_prs(id),
    reviewer_login  TEXT NOT NULL,
    slack_user_id   TEXT,
    nudge_count     INTEGER NOT NULL DEFAULT 1,
    last_nudged_at  TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE(pr_id, reviewer_login)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    pr_id           INTEGER REFERENCES watched_prs(id),
    action          TEXT NOT NULL,
    detail          TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
"""

_CREATE_INDEXES_SQL = """\
CREATE INDEX IF NOT EXISTS idx_comments_pr_id ON comment_records(pr_id);
CREATE INDEX IF NOT EXISTS idx_comments_status ON comment_records(status);
CREATE INDEX IF NOT EXISTS idx_bot_rounds_pr_bot ON bot_rounds(pr_id, bot_name);
CREATE INDEX IF NOT EXISTS idx_nudge_pr_reviewer ON nudge_records(pr_id, reviewer_login);
CREATE INDEX IF NOT EXISTS idx_audit_pr_id ON audit_log(pr_id);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);
"""

# ---------------------------------------------------------------------------
# Database class
# ---------------------------------------------------------------------------


class Database:
    """Synchronous SQLite database access layer.

    All public methods are plain (non-async) so that callers can wrap them
    with ``asyncio.to_thread`` when needed.

    Parameters
    ----------
    db_path:
        Path to the SQLite database file.  The directory will be created
        automatically if it does not exist.  Defaults to
        ``~/.ai-pr/ai-pr.db``.
    """

    def __init__(self, db_path: str | None = None) -> None:
        if db_path is None:
            db_path = str(Path.home() / ".ai-pr" / "ai-pr.db")
        self._db_path = db_path

        # Ensure parent directory exists.
        Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(self._db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")

        self._init_tables()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close the underlying database connection."""
        self._conn.close()

    # ------------------------------------------------------------------
    # PR methods
    # ------------------------------------------------------------------

    def add_pr(
        self,
        *,
        repo_owner: str,
        repo_name: str,
        pr_number: int,
        pr_url: str,
        pr_title: str,
        branch_name: str,
        author: str,
        status: str = "open",
    ) -> int:
        """Insert a new watched PR and return its database ``id``.

        If the PR already exists (same repo_owner/repo_name/pr_number),
        the existing row is left unchanged and its ``id`` is returned.
        """
        now = _now_iso()
        cur = self._conn.execute(
            """
            INSERT INTO watched_prs
                (repo_owner, repo_name, pr_number, pr_url, pr_title,
                 branch_name, author, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(repo_owner, repo_name, pr_number) DO UPDATE SET
                pr_title = excluded.pr_title,
                branch_name = excluded.branch_name,
                status = excluded.status,
                updated_at = excluded.updated_at
            """,
            (repo_owner, repo_name, pr_number, pr_url, pr_title,
             branch_name, author, status, now, now),
        )
        self._conn.commit()
        if cur.lastrowid:
            return cur.lastrowid  # type: ignore[return-value]
        # ON CONFLICT path: look up existing id
        existing = self.get_pr_by_key(repo_owner, repo_name, pr_number)
        return existing["id"] if existing else cur.lastrowid  # type: ignore[return-value]

    def get_pr(self, pr_id: int) -> dict[str, Any] | None:
        """Return a single PR row as a dict, or ``None``."""
        row = self._conn.execute(
            "SELECT * FROM watched_prs WHERE id = ?", (pr_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_pr_by_key(
        self, repo_owner: str, repo_name: str, pr_number: int
    ) -> dict[str, Any] | None:
        """Look up a PR by its natural key (owner, repo, number)."""
        row = self._conn.execute(
            """
            SELECT * FROM watched_prs
            WHERE repo_owner = ? AND repo_name = ? AND pr_number = ?
            """,
            (repo_owner, repo_name, pr_number),
        ).fetchone()
        return dict(row) if row else None

    def get_all_open_prs(self) -> list[dict[str, Any]]:
        """Return all PRs whose status is ``open``."""
        rows = self._conn.execute(
            "SELECT * FROM watched_prs WHERE status = 'open' ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]

    def update_pr_status(self, pr_id: int, status: str) -> None:
        """Update the status of a watched PR."""
        self._conn.execute(
            "UPDATE watched_prs SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now_iso(), pr_id),
        )
        self._conn.commit()

    def get_last_check_time(self, pr_id: int) -> str | None:
        """Return the last poll timestamp for *pr_id*, or ``None``."""
        row = self._conn.execute(
            "SELECT last_check_at FROM watched_prs WHERE id = ?", (pr_id,)
        ).fetchone()
        return row["last_check_at"] if row else None

    def update_last_check_time(self, pr_id: int) -> None:
        """Set the last-check timestamp to *now* for *pr_id*."""
        self._conn.execute(
            "UPDATE watched_prs SET last_check_at = ?, updated_at = ? WHERE id = ?",
            (_now_iso(), _now_iso(), pr_id),
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Comment methods
    # ------------------------------------------------------------------

    def save_comment(
        self,
        pr_id: int,
        *,
        comment_id: int,
        review_id: int | None = None,
        thread_id: str | None = None,
        author: str,
        author_type: str,
        bot_name: str | None = None,
        body: str,
        file_path: str | None = None,
        line_number: int | None = None,
        diff_hunk: str | None = None,
        classification: str | None = None,
        status: str = "pending",
    ) -> int:
        """Persist a review comment and return its database ``id``.

        All enum-like fields (``author_type``, ``classification``,
        ``status``) are passed as plain strings so that callers do not
        need to import model enums.
        """
        now = _now_iso()
        cur = self._conn.execute(
            """
            INSERT INTO comment_records
                (pr_id, comment_id, review_id, thread_id, author,
                 author_type, bot_name, body, file_path, line_number,
                 diff_hunk, classification, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (pr_id, comment_id, review_id, thread_id, author,
             author_type, bot_name, body, file_path, line_number,
             diff_hunk, classification, status, now),
        )
        self._conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    def get_comments_for_pr(self, pr_id: int) -> list[dict[str, Any]]:
        """Return every comment record associated with *pr_id*."""
        rows = self._conn.execute(
            "SELECT * FROM comment_records WHERE pr_id = ? ORDER BY id",
            (pr_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def comment_exists(self, pr_id: int, comment_id: int) -> bool:
        """Return ``True`` if we already track this GitHub comment."""
        row = self._conn.execute(
            "SELECT 1 FROM comment_records WHERE pr_id = ? AND comment_id = ?",
            (pr_id, comment_id),
        ).fetchone()
        return row is not None

    def update_comment_status(
        self,
        pr_id: int,
        comment_id: int,
        status: str,
        *,
        fix_commit_sha: str | None = None,
        reply_body: str | None = None,
    ) -> None:
        """Update processing status (and optional fix metadata) for a comment."""
        fields = ["status = ?", "processed_at = ?"]
        params: list[Any] = [status, _now_iso()]

        if fix_commit_sha is not None:
            fields.append("fix_commit_sha = ?")
            params.append(fix_commit_sha)
        if reply_body is not None:
            fields.append("reply_body = ?")
            params.append(reply_body)

        params.extend([pr_id, comment_id])
        self._conn.execute(
            f"UPDATE comment_records SET {', '.join(fields)} "
            "WHERE pr_id = ? AND comment_id = ?",
            params,
        )
        self._conn.commit()

    def update_comment_classification(
        self, pr_id: int, comment_id: int, classification: str
    ) -> None:
        """Set the AI-determined classification of a comment."""
        self._conn.execute(
            "UPDATE comment_records SET classification = ? "
            "WHERE pr_id = ? AND comment_id = ?",
            (classification, pr_id, comment_id),
        )
        self._conn.commit()

    def increment_attempt_count(self, pr_id: int, comment_id: int) -> None:
        """Bump the fix-attempt counter for a comment by one."""
        self._conn.execute(
            "UPDATE comment_records SET attempt_count = attempt_count + 1 "
            "WHERE pr_id = ? AND comment_id = ?",
            (pr_id, comment_id),
        )
        self._conn.commit()

    def get_approvals(self, pr_id: int) -> set[str]:
        """Return the set of authors who left an ``APPROVED`` review-level comment.

        This inspects stored *comment_records* whose ``author_type`` is
        ``'human'`` and whose ``body`` contains an approval indicator.
        In practice the caller may prefer to query the GitHub API directly;
        this helper exists for offline/cached lookups.

        A more reliable approach is to check the ``status`` field on the
        *watched_prs* row or to keep a dedicated ``reviews`` table.  For now
        we approximate by looking at comments classified as approvals that
        have been stored.  The PR Monitor stores explicit approval info via
        ``update_pr_status`` and ``log_audit``.

        Returns the set of reviewer logins whose *last* recorded review
        status (stored in audit_log detail) was ``APPROVED``.
        """
        rows = self._conn.execute(
            """
            SELECT detail FROM audit_log
            WHERE pr_id = ? AND action = 'approval_recorded'
            ORDER BY id
            """,
            (pr_id,),
        ).fetchall()

        approvers: set[str] = set()
        for row in rows:
            try:
                data = json.loads(row["detail"])
                login = data.get("login")
                state = data.get("state")
                if login and state == "APPROVED":
                    approvers.add(login)
                elif login and state != "APPROVED":
                    approvers.discard(login)
            except (json.JSONDecodeError, TypeError):
                continue
        return approvers

    # ------------------------------------------------------------------
    # Bot round methods
    # ------------------------------------------------------------------

    def get_bot_round_count(self, pr_id: int, bot_name: str) -> int:
        """Return the number of recorded fix rounds for a bot on a PR."""
        row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM bot_rounds "
            "WHERE pr_id = ? AND bot_name = ?",
            (pr_id, bot_name),
        ).fetchone()
        return row["cnt"] if row else 0

    def get_bot_rounds(self, pr_id: int, bot_name: str) -> list[dict[str, Any]]:
        """Return all bot round records for *pr_id* / *bot_name*, ordered by round."""
        rows = self._conn.execute(
            "SELECT * FROM bot_rounds "
            "WHERE pr_id = ? AND bot_name = ? ORDER BY round_number",
            (pr_id, bot_name),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_bot_round(
        self,
        *,
        pr_id: int,
        bot_name: str,
        round_number: int,
        comment_count: int,
        fixed_count: int = 0,
        commit_sha: str | None = None,
    ) -> int:
        """Record a new bot processing round and return its database ``id``."""
        cur = self._conn.execute(
            """
            INSERT INTO bot_rounds
                (pr_id, bot_name, round_number, comment_count, fixed_count,
                 commit_sha, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (pr_id, bot_name, round_number, comment_count, fixed_count,
             commit_sha, _now_iso()),
        )
        self._conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    # ------------------------------------------------------------------
    # Nudge methods
    # ------------------------------------------------------------------

    def get_nudge_record(
        self, pr_id: int, reviewer_login: str
    ) -> dict[str, Any] | None:
        """Return the nudge record for a reviewer on a PR, or ``None``."""
        row = self._conn.execute(
            "SELECT * FROM nudge_records "
            "WHERE pr_id = ? AND reviewer_login = ?",
            (pr_id, reviewer_login),
        ).fetchone()
        return dict(row) if row else None

    def upsert_nudge_record(
        self,
        pr_id: int,
        reviewer_login: str,
        slack_user_id: str | None = None,
    ) -> None:
        """Insert or update a nudge record (incrementing the count)."""
        now = _now_iso()
        existing = self.get_nudge_record(pr_id, reviewer_login)
        if existing is None:
            self._conn.execute(
                """
                INSERT INTO nudge_records
                    (pr_id, reviewer_login, slack_user_id,
                     nudge_count, last_nudged_at, created_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (pr_id, reviewer_login, slack_user_id, now, now),
            )
        else:
            self._conn.execute(
                """
                UPDATE nudge_records
                SET nudge_count = nudge_count + 1,
                    last_nudged_at = ?,
                    slack_user_id = COALESCE(?, slack_user_id)
                WHERE pr_id = ? AND reviewer_login = ?
                """,
                (now, slack_user_id, pr_id, reviewer_login),
            )
        self._conn.commit()

    def get_nudge_records_for_pr(self, pr_id: int) -> list[dict[str, Any]]:
        """Return all nudge records associated with *pr_id*."""
        rows = self._conn.execute(
            "SELECT * FROM nudge_records WHERE pr_id = ? ORDER BY id",
            (pr_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Audit log
    # ------------------------------------------------------------------

    def log_audit(
        self,
        pr_id: int | None,
        action: str,
        detail: dict[str, Any] | str | None = None,
    ) -> int:
        """Append an entry to the audit log and return its ``id``.

        *detail* can be a dict (serialised as JSON) or a plain string.
        """
        if isinstance(detail, dict):
            detail_str: str | None = json.dumps(detail, ensure_ascii=False)
        else:
            detail_str = detail
        cur = self._conn.execute(
            """
            INSERT INTO audit_log (pr_id, action, detail, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (pr_id, action, detail_str, _now_iso()),
        )
        self._conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    def get_audit_logs(
        self,
        pr_id: int | None = None,
        action: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Query the audit log with optional filters."""
        clauses: list[str] = []
        params: list[Any] = []
        if pr_id is not None:
            clauses.append("pr_id = ?")
            params.append(pr_id)
        if action is not None:
            clauses.append("action = ?")
            params.append(action)

        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self._conn.execute(
            f"SELECT * FROM audit_log{where} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _init_tables(self) -> None:
        """Create tables and indexes if they do not already exist."""
        self._conn.executescript(_CREATE_TABLES_SQL)
        self._conn.executescript(_CREATE_INDEXES_SQL)
