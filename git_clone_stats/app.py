#!/usr/bin/env python3
"""
GitHub Repository Clone Statistics Tracker

Tracks and stores GitHub repository traffic statistics (clones, views, stars,
forks, top referrers, and popular paths) in a SQLite (or Firestore) database.
"""

import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from .config import (
    load_env,
    resolve_database_path,
    resolve_github_token,
    resolve_github_username,
)
from .models import (
    CloneRecord,
    PopularPathRecord,
    ReferrerRecord,
    RepoSyncResult,
    ViewRecord,
)


def _utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp ending in Z."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _utc_today_str() -> str:
    """Return today's UTC date string (YYYY-MM-DD)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _normalize_user_id(user_id: Optional[int]) -> int:
    """Normalize legacy None user_id to 0 for composite SQLite primary keys."""
    return int(user_id) if user_id is not None else 0


class DatabaseManager:
    """Handles all SQLite database operations for repository statistics."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn: Optional[sqlite3.Connection] = None
        self.logger = logging.getLogger(__name__)

    def __enter__(self) -> "DatabaseManager":
        if self.db_path != ":memory:":
            parent = Path(self.db_path).expanduser().parent
            if str(parent) and not parent.exists():
                parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout = 5000")
        if self.db_path != ":memory:":
            try:
                self.conn.execute("PRAGMA journal_mode = WAL")
            except sqlite3.Error as exc:
                self.logger.debug("Could not enable WAL mode: %s", exc)
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self.conn:
            self.conn.close()
            self.conn = None

    def _require_conn(self) -> sqlite3.Connection:
        if self.conn is None:
            raise RuntimeError("DatabaseManager must be used as a context manager")
        return self.conn

    def setup_database(self) -> None:
        """Create required tables and migrate legacy schemas safely."""
        conn = self._require_conn()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        github_id INTEGER UNIQUE NOT NULL,
                        github_username TEXT NOT NULL,
                        github_name TEXT,
                        github_email TEXT,
                        github_avatar_url TEXT,
                        github_token TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        last_login TEXT NOT NULL
                    )
                    """
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS clone_history (
                        repo TEXT NOT NULL,
                        timestamp TEXT NOT NULL,
                        count INTEGER NOT NULL,
                        uniques INTEGER NOT NULL,
                        user_id INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (repo, timestamp, user_id)
                    )
                    """
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS view_history (
                        repo TEXT NOT NULL,
                        timestamp TEXT NOT NULL,
                        count INTEGER NOT NULL,
                        uniques INTEGER NOT NULL,
                        user_id INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (repo, timestamp, user_id)
                    )
                    """
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS tracked_repos (
                        repo_name TEXT NOT NULL,
                        added_at TEXT NOT NULL,
                        is_active INTEGER NOT NULL DEFAULT 1,
                        last_sync TEXT,
                        owner_type TEXT NOT NULL DEFAULT 'user',
                        user_id INTEGER NOT NULL DEFAULT 0,
                        last_sync_error TEXT,
                        PRIMARY KEY (repo_name, user_id)
                    )
                    """
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS repo_stars (
                        repo TEXT NOT NULL,
                        star_count INTEGER NOT NULL,
                        last_updated TEXT NOT NULL,
                        user_id INTEGER NOT NULL DEFAULT 0,
                        forks_count INTEGER NOT NULL DEFAULT 0,
                        open_issues_count INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (repo, user_id)
                    )
                    """
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS referrer_snapshots (
                        repo TEXT NOT NULL,
                        snapshot_date TEXT NOT NULL,
                        referrer TEXT NOT NULL,
                        count INTEGER NOT NULL,
                        uniques INTEGER NOT NULL,
                        user_id INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (repo, snapshot_date, referrer, user_id)
                    )
                    """
                )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS popular_path_snapshots (
                        repo TEXT NOT NULL,
                        snapshot_date TEXT NOT NULL,
                        path TEXT NOT NULL,
                        title TEXT NOT NULL DEFAULT '',
                        count INTEGER NOT NULL,
                        uniques INTEGER NOT NULL,
                        user_id INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (repo, snapshot_date, path, user_id)
                    )
                    """
                )

                self._migrate_legacy_schema(conn)

                # Helpful indexes for dashboard and history queries
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_clone_history_lookup "
                    "ON clone_history (user_id, repo, timestamp)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_view_history_lookup "
                    "ON view_history (user_id, repo, timestamp)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tracked_repos_active "
                    "ON tracked_repos (user_id, is_active)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_referrer_snapshots_lookup "
                    "ON referrer_snapshots (user_id, repo, snapshot_date)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_popular_path_snapshots_lookup "
                    "ON popular_path_snapshots (user_id, repo, snapshot_date)"
                )

            self.logger.debug("Database setup complete.")
        except sqlite3.Error as e:
            self.logger.error("Database setup failed: %s", e)
            raise

    def _table_columns(self, conn: sqlite3.Connection, table: str) -> Dict[str, sqlite3.Row]:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {row["name"]: row for row in rows}

    def _migrate_legacy_schema(self, conn: sqlite3.Connection) -> None:
        """Upgrade older single-user/nullable-user_id tables without losing any rows."""
        # 1. Ensure missing columns exist before normalizing or rebuilding
        tracked_cols = self._table_columns(conn, "tracked_repos")
        if "last_sync" not in tracked_cols:
            conn.execute("ALTER TABLE tracked_repos ADD COLUMN last_sync TEXT")
        if "owner_type" not in tracked_cols:
            conn.execute("ALTER TABLE tracked_repos ADD COLUMN owner_type TEXT NOT NULL DEFAULT 'user'")
        if "user_id" not in tracked_cols:
            conn.execute("ALTER TABLE tracked_repos ADD COLUMN user_id INTEGER NOT NULL DEFAULT 0")
        if "last_sync_error" not in tracked_cols:
            conn.execute("ALTER TABLE tracked_repos ADD COLUMN last_sync_error TEXT")

        stars_cols = self._table_columns(conn, "repo_stars")
        if "user_id" not in stars_cols:
            conn.execute("ALTER TABLE repo_stars ADD COLUMN user_id INTEGER NOT NULL DEFAULT 0")
        if "forks_count" not in stars_cols:
            conn.execute("ALTER TABLE repo_stars ADD COLUMN forks_count INTEGER NOT NULL DEFAULT 0")
        if "open_issues_count" not in stars_cols:
            conn.execute("ALTER TABLE repo_stars ADD COLUMN open_issues_count INTEGER NOT NULL DEFAULT 0")

        for history_table in ("clone_history", "view_history"):
            cols = self._table_columns(conn, history_table)
            if "user_id" not in cols:
                conn.execute(f"ALTER TABLE {history_table} ADD COLUMN user_id INTEGER NOT NULL DEFAULT 0")

        # 2. Normalize NULL user_id values to 0 across legacy tables
        for table in ("clone_history", "view_history", "tracked_repos", "repo_stars"):
            conn.execute(f"UPDATE {table} SET user_id = 0 WHERE user_id IS NULL")

        # 3. Rebuild legacy tables whose PRIMARY KEY omitted user_id so multi-user rows don't collide
        self._rebuild_if_pk_missing_user_id(
            conn,
            "clone_history",
            """
            CREATE TABLE clone_history__new (
                repo TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                count INTEGER NOT NULL,
                uniques INTEGER NOT NULL,
                user_id INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (repo, timestamp, user_id)
            )
            """,
            """
            INSERT OR REPLACE INTO clone_history__new (repo, timestamp, count, uniques, user_id)
            SELECT repo, timestamp, count, uniques, COALESCE(user_id, 0) FROM clone_history
            """,
        )
        self._rebuild_if_pk_missing_user_id(
            conn,
            "view_history",
            """
            CREATE TABLE view_history__new (
                repo TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                count INTEGER NOT NULL,
                uniques INTEGER NOT NULL,
                user_id INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (repo, timestamp, user_id)
            )
            """,
            """
            INSERT OR REPLACE INTO view_history__new (repo, timestamp, count, uniques, user_id)
            SELECT repo, timestamp, count, uniques, COALESCE(user_id, 0) FROM view_history
            """,
        )
        self._rebuild_if_pk_missing_user_id(
            conn,
            "tracked_repos",
            """
            CREATE TABLE tracked_repos__new (
                repo_name TEXT NOT NULL,
                added_at TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                last_sync TEXT,
                owner_type TEXT NOT NULL DEFAULT 'user',
                user_id INTEGER NOT NULL DEFAULT 0,
                last_sync_error TEXT,
                PRIMARY KEY (repo_name, user_id)
            )
            """,
            """
            INSERT OR REPLACE INTO tracked_repos__new
                (repo_name, added_at, is_active, last_sync, owner_type, user_id, last_sync_error)
            SELECT
                repo_name,
                added_at,
                COALESCE(is_active, 1),
                last_sync,
                COALESCE(owner_type, 'user'),
                COALESCE(user_id, 0),
                last_sync_error
            FROM tracked_repos
            """,
        )
        self._rebuild_if_pk_missing_user_id(
            conn,
            "repo_stars",
            """
            CREATE TABLE repo_stars__new (
                repo TEXT NOT NULL,
                star_count INTEGER NOT NULL,
                last_updated TEXT NOT NULL,
                user_id INTEGER NOT NULL DEFAULT 0,
                forks_count INTEGER NOT NULL DEFAULT 0,
                open_issues_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (repo, user_id)
            )
            """,
            """
            INSERT OR REPLACE INTO repo_stars__new
                (repo, star_count, last_updated, user_id, forks_count, open_issues_count)
            SELECT
                repo,
                star_count,
                last_updated,
                COALESCE(user_id, 0),
                COALESCE(forks_count, 0),
                COALESCE(open_issues_count, 0)
            FROM repo_stars
            """,
        )

    def _rebuild_if_pk_missing_user_id(
        self,
        conn: sqlite3.Connection,
        table: str,
        create_sql: str,
        copy_sql: str,
    ) -> None:
        cols = self._table_columns(conn, table)
        user_col = cols.get("user_id")
        if user_col is not None and int(user_col["pk"]) > 0:
            return
        self.logger.info("Migrating %s primary key to include user_id", table)
        conn.execute(f"DROP TABLE IF EXISTS {table}__new")
        conn.execute(create_sql)
        conn.execute(copy_sql)
        conn.execute(f"DROP TABLE {table}")
        conn.execute(f"ALTER TABLE {table}__new RENAME TO {table}")

    def _execute_query(self, query: str, params: tuple = (), fetch_all: bool = True) -> Any:
        """Execute a database query with consistent error handling."""
        conn = self._require_conn()
        try:
            with conn:
                cursor = conn.execute(query, params)
                return cursor.fetchall() if fetch_all else cursor.fetchone()
        except sqlite3.Error as e:
            self.logger.error("Database query failed: %s", e)
            return [] if fetch_all else None

    def get_existing_timestamps(self, repo: str, user_id: Optional[int] = None) -> List[str]:
        """Get all existing clone timestamps for a given repository."""
        uid = _normalize_user_id(user_id)
        rows = self._execute_query(
            "SELECT timestamp FROM clone_history WHERE repo = ? AND user_id = ?",
            (repo, uid),
        )
        return [row["timestamp"] for row in rows] if rows else []

    def insert_clone_records(
        self,
        repo: str,
        records: List[CloneRecord],
        user_id: Optional[int] = None,
    ) -> None:
        """Insert new clone records into the database."""
        if not records:
            return
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        insert_data = [(repo, r.timestamp, r.count, r.uniques, uid) for r in records]
        with conn:
            conn.executemany(
                "INSERT OR IGNORE INTO clone_history (repo, timestamp, count, uniques, user_id) "
                "VALUES (?, ?, ?, ?, ?)",
                insert_data,
            )
        self.logger.info("Inserted %d new clone records for %s.", len(records), repo)

    def upsert_clone_records(
        self,
        repo: str,
        records: List[CloneRecord],
        user_id: Optional[int] = None,
    ) -> None:
        """Insert or update clone records in the database."""
        if not records:
            return
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        upsert_data = [(repo, r.timestamp, r.count, r.uniques, uid) for r in records]
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO clone_history (repo, timestamp, count, uniques, user_id) "
                "VALUES (?, ?, ?, ?, ?)",
                upsert_data,
            )
        self.logger.info("Upserted %d clone records for %s.", len(records), repo)

    def upsert_view_records(
        self,
        repo: str,
        records: List[ViewRecord],
        user_id: Optional[int] = None,
    ) -> None:
        """Insert or update view records in the database."""
        if not records:
            return
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        upsert_data = [(repo, r.timestamp, r.count, r.uniques, uid) for r in records]
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO view_history (repo, timestamp, count, uniques, user_id) "
                "VALUES (?, ?, ?, ?, ?)",
                upsert_data,
            )
        self.logger.info("Upserted %d view records for %s.", len(records), repo)

    def upsert_referrer_records(
        self,
        repo: str,
        records: List[ReferrerRecord],
        snapshot_date: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> None:
        """Store a daily snapshot of GitHub's rolling 14-day top referrers."""
        if not records:
            return
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        snap = snapshot_date or _utc_today_str()
        upsert_data = [(repo, snap, r.referrer, r.count, r.uniques, uid) for r in records]
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO referrer_snapshots "
                "(repo, snapshot_date, referrer, count, uniques, user_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                upsert_data,
            )
        self.logger.info("Upserted %d referrer records for %s (%s).", len(records), repo, snap)

    def upsert_popular_path_records(
        self,
        repo: str,
        records: List[PopularPathRecord],
        snapshot_date: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> None:
        """Store a daily snapshot of GitHub's rolling 14-day popular paths."""
        if not records:
            return
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        snap = snapshot_date or _utc_today_str()
        upsert_data = [(repo, snap, r.path, r.title, r.count, r.uniques, uid) for r in records]
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO popular_path_snapshots "
                "(repo, snapshot_date, path, title, count, uniques, user_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                upsert_data,
            )
        self.logger.info("Upserted %d popular path records for %s (%s).", len(records), repo, snap)

    def get_tracked_repos(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """Get actively tracked repositories for a specific user (or legacy user_id=0)."""
        uid = _normalize_user_id(user_id)
        rows = self._execute_query(
            "SELECT repo_name, owner_type, last_sync, last_sync_error "
            "FROM tracked_repos WHERE is_active = 1 AND user_id = ? "
            "ORDER BY repo_name",
            (uid,),
        )
        if not rows:
            return []
        return [
            {
                "repo_name": row["repo_name"],
                "owner_type": row["owner_type"] or "user",
                "last_sync": row["last_sync"],
                "last_sync_error": row["last_sync_error"],
            }
            for row in rows
        ]

    def get_tracked_repo_names(self, user_id: Optional[int] = None) -> List[str]:
        """Get just the repository names (for backward compatibility)."""
        return [repo["repo_name"] for repo in self.get_tracked_repos(user_id)]

    def add_tracked_repo(
        self,
        repo_name: str,
        owner_type: str = "user",
        user_id: Optional[int] = None,
    ) -> bool:
        """Add or reactivate a tracked repository."""
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT INTO tracked_repos (repo_name, added_at, is_active, owner_type, user_id)
                    VALUES (?, ?, 1, ?, ?)
                    ON CONFLICT(repo_name, user_id) DO UPDATE SET
                        is_active = 1,
                        owner_type = excluded.owner_type,
                        last_sync_error = NULL
                    """,
                    (repo_name, _utc_now_iso(), owner_type, uid),
                )
            self.logger.info(
                "Added %s to tracked repos (owner_type=%s, user_id=%s).",
                repo_name,
                owner_type,
                uid,
            )
            return True
        except sqlite3.Error as e:
            self.logger.error("Failed to add tracked repo %s: %s", repo_name, e)
            return False

    def remove_tracked_repo(self, repo_name: str, user_id: Optional[int] = None) -> bool:
        """Mark a repository as inactive (preserves historical data)."""
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        try:
            with conn:
                conn.execute(
                    "UPDATE tracked_repos SET is_active = 0 WHERE repo_name = ? AND user_id = ?",
                    (repo_name, uid),
                )
            self.logger.info("Removed %s from tracked repos (user_id=%s).", repo_name, uid)
            return True
        except sqlite3.Error as e:
            self.logger.error("Failed to remove tracked repo %s: %s", repo_name, e)
            return False

    def update_tracked_repo(
        self,
        repo_name: str,
        user_id: Optional[int] = None,
        error: Optional[str] = None,
    ) -> None:
        """Update last_sync (on success) or last_sync_error (on failure) for a tracked repo."""
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        try:
            with conn:
                if error is None:
                    conn.execute(
                        "UPDATE tracked_repos SET last_sync = ?, last_sync_error = NULL "
                        "WHERE repo_name = ? AND user_id = ?",
                        (_utc_now_iso(), repo_name, uid),
                    )
                else:
                    conn.execute(
                        "UPDATE tracked_repos SET last_sync_error = ? "
                        "WHERE repo_name = ? AND user_id = ?",
                        (error[:500], repo_name, uid),
                    )
        except sqlite3.Error as e:
            self.logger.error("Failed to update sync state for %s: %s", repo_name, e)

    def update_repo_metadata(
        self,
        repo: str,
        star_count: int,
        forks_count: int = 0,
        open_issues_count: int = 0,
        user_id: Optional[int] = None,
    ) -> bool:
        """Update star, fork, and open-issue counts for a repository."""
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        try:
            with conn:
                conn.execute(
                    "INSERT OR REPLACE INTO repo_stars "
                    "(repo, star_count, last_updated, user_id, forks_count, open_issues_count) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (repo, int(star_count), _utc_now_iso(), uid, int(forks_count), int(open_issues_count)),
                )
            self.logger.info(
                "Updated metadata for %s: stars=%d, forks=%d", repo, star_count, forks_count
            )
            return True
        except sqlite3.Error as e:
            self.logger.error("Failed to update metadata for %s: %s", repo, e)
            return False

    def update_repo_stars(
        self,
        repo: str,
        star_count: int,
        user_id: Optional[int] = None,
    ) -> bool:
        """Backward-compatible helper to update star count while preserving forks."""
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        row = self._execute_query(
            "SELECT forks_count, open_issues_count FROM repo_stars WHERE repo = ? AND user_id = ?",
            (repo, uid),
            fetch_all=False,
        )
        forks = row["forks_count"] if row else 0
        issues = row["open_issues_count"] if row else 0
        return self.update_repo_metadata(repo, star_count, forks, issues, user_id=uid)

    def get_repo_stars(self, repo: str, user_id: Optional[int] = None) -> Optional[int]:
        """Get star count for a repository."""
        uid = _normalize_user_id(user_id)
        row = self._execute_query(
            "SELECT star_count FROM repo_stars WHERE repo = ? AND user_id = ?",
            (repo, uid),
            fetch_all=False,
        )
        return row["star_count"] if row else None

    def export_database(self, user_id: Optional[int] = None) -> Dict[str, Any]:
        """Export all statistics scoped to the given user (or legacy user_id=0)."""
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        try:
            with conn:
                export_data: Dict[str, Any] = {
                    "export_timestamp": _utc_now_iso(),
                    "version": "1.1",
                    "clone_history": [],
                    "view_history": [],
                    "tracked_repos": [],
                    "repo_stars": [],
                    "referrer_snapshots": [],
                    "popular_path_snapshots": [],
                }

                for row in conn.execute(
                    "SELECT repo, timestamp, count, uniques FROM clone_history "
                    "WHERE user_id = ? ORDER BY repo, timestamp",
                    (uid,),
                ):
                    export_data["clone_history"].append(dict(row))

                for row in conn.execute(
                    "SELECT repo, timestamp, count, uniques FROM view_history "
                    "WHERE user_id = ? ORDER BY repo, timestamp",
                    (uid,),
                ):
                    export_data["view_history"].append(dict(row))

                for row in conn.execute(
                    "SELECT repo_name, added_at, is_active, owner_type, last_sync "
                    "FROM tracked_repos WHERE user_id = ? ORDER BY repo_name",
                    (uid,),
                ):
                    entry = dict(row)
                    entry["owner_type"] = entry.get("owner_type") or "user"
                    export_data["tracked_repos"].append(entry)

                for row in conn.execute(
                    "SELECT repo, star_count, forks_count, open_issues_count, last_updated "
                    "FROM repo_stars WHERE user_id = ? ORDER BY repo",
                    (uid,),
                ):
                    export_data["repo_stars"].append(dict(row))

                for row in conn.execute(
                    "SELECT repo, snapshot_date, referrer, count, uniques "
                    "FROM referrer_snapshots WHERE user_id = ? "
                    "ORDER BY repo, snapshot_date, count DESC",
                    (uid,),
                ):
                    export_data["referrer_snapshots"].append(dict(row))

                for row in conn.execute(
                    "SELECT repo, snapshot_date, path, title, count, uniques "
                    "FROM popular_path_snapshots WHERE user_id = ? "
                    "ORDER BY repo, snapshot_date, count DESC",
                    (uid,),
                ):
                    export_data["popular_path_snapshots"].append(dict(row))

                return export_data
        except sqlite3.Error as e:
            self.logger.error("Failed to export database: %s", e)
            raise

    def import_database(
        self,
        import_data: Dict[str, Any],
        replace_existing: bool = False,
        user_id: Optional[int] = None,
    ) -> bool:
        """Import statistics from an export dictionary scoped to user_id."""
        conn = self._require_conn()
        uid = _normalize_user_id(user_id)
        try:
            with conn:
                if replace_existing:
                    for table in (
                        "clone_history",
                        "view_history",
                        "tracked_repos",
                        "repo_stars",
                        "referrer_snapshots",
                        "popular_path_snapshots",
                    ):
                        conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))

                clone_records = import_data.get("clone_history", [])
                if clone_records:
                    conn.executemany(
                        "INSERT OR IGNORE INTO clone_history "
                        "(repo, timestamp, count, uniques, user_id) VALUES (?, ?, ?, ?, ?)",
                        [
                            (r["repo"], r["timestamp"], r["count"], r["uniques"], uid)
                            for r in clone_records
                        ],
                    )

                view_records = import_data.get("view_history", [])
                if view_records:
                    conn.executemany(
                        "INSERT OR IGNORE INTO view_history "
                        "(repo, timestamp, count, uniques, user_id) VALUES (?, ?, ?, ?, ?)",
                        [
                            (r["repo"], r["timestamp"], r["count"], r["uniques"], uid)
                            for r in view_records
                        ],
                    )

                tracked_repos = import_data.get("tracked_repos", [])
                if tracked_repos:
                    conn.executemany(
                        "INSERT OR REPLACE INTO tracked_repos "
                        "(repo_name, added_at, is_active, owner_type, last_sync, user_id) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        [
                            (
                                r["repo_name"],
                                r.get("added_at") or _utc_now_iso(),
                                r.get("is_active", 1),
                                r.get("owner_type") or "user",
                                r.get("last_sync"),
                                uid,
                            )
                            for r in tracked_repos
                        ],
                    )

                star_records = import_data.get("repo_stars", [])
                if star_records:
                    conn.executemany(
                        "INSERT OR REPLACE INTO repo_stars "
                        "(repo, star_count, last_updated, user_id, forks_count, open_issues_count) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        [
                            (
                                r["repo"],
                                r["star_count"],
                                r.get("last_updated") or _utc_now_iso(),
                                uid,
                                r.get("forks_count", 0),
                                r.get("open_issues_count", 0),
                            )
                            for r in star_records
                        ],
                    )

                referrer_records = import_data.get("referrer_snapshots", [])
                if referrer_records:
                    conn.executemany(
                        "INSERT OR REPLACE INTO referrer_snapshots "
                        "(repo, snapshot_date, referrer, count, uniques, user_id) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        [
                            (
                                r["repo"],
                                r["snapshot_date"],
                                r["referrer"],
                                r["count"],
                                r["uniques"],
                                uid,
                            )
                            for r in referrer_records
                        ],
                    )

                path_records = import_data.get("popular_path_snapshots", [])
                if path_records:
                    conn.executemany(
                        "INSERT OR REPLACE INTO popular_path_snapshots "
                        "(repo, snapshot_date, path, title, count, uniques, user_id) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        [
                            (
                                r["repo"],
                                r["snapshot_date"],
                                r["path"],
                                r.get("title", ""),
                                r["count"],
                                r["uniques"],
                                uid,
                            )
                            for r in path_records
                        ],
                    )

            self.logger.info("Database import completed successfully (user_id=%s)", uid)
            return True
        except (sqlite3.Error, KeyError, TypeError) as e:
            self.logger.error("Failed to import database: %s", e)
            return False

    # --- User management methods for OAuth support ---

    def create_or_update_user(self, github_user_data: Dict[str, Any], github_token: str) -> int:
        """Create or update a user record from GitHub OAuth data."""
        conn = self._require_conn()
        try:
            with conn:
                existing_user = conn.execute(
                    "SELECT id FROM users WHERE github_id = ?",
                    (github_user_data["id"],),
                ).fetchone()

                current_time = _utc_now_iso()

                if existing_user:
                    user_id = int(existing_user["id"])
                    conn.execute(
                        """
                        UPDATE users SET
                            github_username = ?, github_name = ?, github_email = ?,
                            github_avatar_url = ?, github_token = ?, last_login = ?
                        WHERE id = ?
                        """,
                        (
                            github_user_data["login"],
                            github_user_data.get("name"),
                            github_user_data.get("email"),
                            github_user_data.get("avatar_url"),
                            github_token,
                            current_time,
                            user_id,
                        ),
                    )
                else:
                    cursor = conn.execute(
                        """
                        INSERT INTO users (
                            github_id, github_username, github_name, github_email,
                            github_avatar_url, github_token, created_at, last_login
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            github_user_data["id"],
                            github_user_data["login"],
                            github_user_data.get("name"),
                            github_user_data.get("email"),
                            github_user_data.get("avatar_url"),
                            github_token,
                            current_time,
                            current_time,
                        ),
                    )
                    user_id = int(cursor.lastrowid)

                self.logger.info(
                    "Created/updated user: %s (ID: %d)", github_user_data["login"], user_id
                )
                return user_id
        except sqlite3.Error as e:
            self.logger.error("Failed to create/update user: %s", e)
            raise

    def get_user_by_github_id(self, github_id: int) -> Optional[Dict[str, Any]]:
        """Get user record by GitHub ID."""
        row = self._execute_query(
            "SELECT id, github_id, github_username, github_name, github_email, "
            "github_avatar_url, github_token FROM users WHERE github_id = ?",
            (github_id,),
            fetch_all=False,
        )
        return dict(row) if row else None

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Get user record by internal user ID."""
        row = self._execute_query(
            "SELECT id, github_id, github_username, github_name, github_email, "
            "github_avatar_url, github_token FROM users WHERE id = ?",
            (user_id,),
            fetch_all=False,
        )
        return dict(row) if row else None

    def get_all_users(self) -> List[Dict[str, Any]]:
        """Get all OAuth users (used by scheduled sync when OAuth users exist)."""
        rows = self._execute_query(
            "SELECT id, github_id, github_username, github_token FROM users ORDER BY id"
        )
        return [dict(row) for row in rows] if rows else []


class GitHubStatsTracker:
    """Fetches GitHub traffic and repository metadata and persists it."""

    def __init__(
        self,
        github_token: str,
        github_username: str,
        repos: List[str],
        db_manager: Any,
        user_id: Optional[int] = None,
        github_org: Optional[str] = None,
        max_retries: int = 3,
        backoff_base: float = 1.0,
    ):
        self.github_token = github_token
        self.github_username = github_username
        self.github_org = github_org if github_org is not None else os.environ.get("GITHUB_ORG")
        self.repos = repos
        self.db_manager = db_manager
        self.user_id = user_id
        self.max_retries = max_retries
        self.backoff_base = backoff_base

        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {github_token}",
                "Accept": "application/vnd.github.v3+json",
                "User-Agent": "git-clone-stats",
            }
        )
        self.logger = logging.getLogger(__name__)

    def _get_repo_path(self, repo_name: str, owner_type: str = "user") -> str:
        """Resolve full 'owner/repo' path."""
        if "/" in repo_name:
            return repo_name

        if owner_type == "org":
            if self.github_org:
                owner = self.github_org
            else:
                self.logger.warning(
                    "Repository %s marked as org but GITHUB_ORG not set; falling back to %s",
                    repo_name,
                    self.github_username,
                )
                owner = self.github_username
        else:
            owner = self.github_username

        return f"{owner}/{repo_name}"

    def _github_get(self, url: str) -> Any:
        """GET from GitHub API with transient retry/backoff and rate-limit diagnostics."""
        last_exc: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            try:
                response = self.session.get(url, timeout=30)
                remaining = response.headers.get("X-RateLimit-Remaining")
                if remaining is not None and remaining.isdigit() and int(remaining) < 20:
                    self.logger.warning("GitHub API rate limit low: %s remaining", remaining)

                if response.status_code in (429, 500, 502, 503, 504):
                    if attempt < self.max_retries:
                        retry_after = response.headers.get("Retry-After")
                        delay = (
                            float(retry_after)
                            if retry_after and retry_after.isdigit()
                            else self.backoff_base * (2 ** (attempt - 1))
                        )
                        self.logger.warning(
                            "Transient HTTP %d for %s; retrying in %.1fs (%d/%d)",
                            response.status_code,
                            url,
                            delay,
                            attempt,
                            self.max_retries,
                        )
                        time.sleep(delay)
                        continue

                if response.status_code == 401:
                    raise RuntimeError("GitHub authentication failed (401): token may be invalid or expired")
                if response.status_code == 403 and remaining == "0":
                    raise RuntimeError("GitHub API rate limit exceeded (403)")

                response.raise_for_status()
                return response.json()
            except requests.RequestException as exc:
                last_exc = exc
                status = getattr(getattr(exc, "response", None), "status_code", None)
                # Do not retry deterministic client errors (401/403/404/422)
                if status in (400, 401, 403, 404, 422):
                    raise
                if attempt < self.max_retries:
                    delay = self.backoff_base * (2 ** (attempt - 1))
                    self.logger.warning(
                        "Network error for %s (%s); retrying in %.1fs (%d/%d)",
                        url,
                        exc,
                        delay,
                        attempt,
                        self.max_retries,
                    )
                    time.sleep(delay)
                    continue
                raise

        if last_exc:
            raise last_exc
        raise RuntimeError(f"Failed to fetch {url}")

    def _fetch_clone_data(self, repo: str, owner_type: str = "user") -> Dict[str, Any]:
        repo_path = self._get_repo_path(repo, owner_type)
        return self._github_get(f"https://api.github.com/repos/{repo_path}/traffic/clones")

    def _fetch_view_data(self, repo: str, owner_type: str = "user") -> Dict[str, Any]:
        repo_path = self._get_repo_path(repo, owner_type)
        return self._github_get(f"https://api.github.com/repos/{repo_path}/traffic/views")

    def _fetch_referrers_data(self, repo: str, owner_type: str = "user") -> List[Dict[str, Any]]:
        repo_path = self._get_repo_path(repo, owner_type)
        return self._github_get(f"https://api.github.com/repos/{repo_path}/traffic/popular/referrers")

    def _fetch_popular_paths_data(self, repo: str, owner_type: str = "user") -> List[Dict[str, Any]]:
        repo_path = self._get_repo_path(repo, owner_type)
        return self._github_get(f"https://api.github.com/repos/{repo_path}/traffic/popular/paths")

    def _fetch_repo_metadata(self, repo: str, owner_type: str = "user") -> Dict[str, Any]:
        repo_path = self._get_repo_path(repo, owner_type)
        return self._github_get(f"https://api.github.com/repos/{repo_path}")

    def _update_repository(self, repo: str, owner_type: str = "user") -> RepoSyncResult:
        """Update clones, views, stars/forks, referrers, and popular paths for a repo."""
        self.logger.info("Updating data for %s (%s)", repo, owner_type)
        result = RepoSyncResult(repo=repo, owner_type=owner_type, success=True)

        # Clones
        clone_data = self._fetch_clone_data(repo, owner_type)
        clone_records = [CloneRecord.from_github_entry(e) for e in clone_data.get("clones", [])]
        if clone_records:
            self.db_manager.upsert_clone_records(repo, clone_records, user_id=self.user_id)
        result.clones_updated = len(clone_records)

        # Views
        view_data = self._fetch_view_data(repo, owner_type)
        view_records = [ViewRecord.from_github_entry(e) for e in view_data.get("views", [])]
        if view_records:
            self.db_manager.upsert_view_records(repo, view_records, user_id=self.user_id)
        result.views_updated = len(view_records)

        # Repository metadata (stars, forks, open issues)
        metadata = self._fetch_repo_metadata(repo, owner_type)
        star_count = int(metadata.get("stargazers_count", 0))
        forks_count = int(metadata.get("forks_count", 0))
        open_issues_count = int(metadata.get("open_issues_count", 0))
        if hasattr(self.db_manager, "update_repo_metadata"):
            self.db_manager.update_repo_metadata(
                repo,
                star_count=star_count,
                forks_count=forks_count,
                open_issues_count=open_issues_count,
                user_id=self.user_id,
            )
        else:
            self.db_manager.update_repo_stars(repo, star_count)
        result.stars = star_count
        result.forks = forks_count

        # Top referrers & popular paths (non-fatal if endpoint unavailable)
        snapshot_date = _utc_today_str()
        if hasattr(self.db_manager, "upsert_referrer_records"):
            try:
                ref_raw = self._fetch_referrers_data(repo, owner_type)
                ref_records = [ReferrerRecord.from_github_entry(e) for e in (ref_raw or [])]
                if ref_records:
                    self.db_manager.upsert_referrer_records(
                        repo, ref_records, snapshot_date=snapshot_date, user_id=self.user_id
                    )
                result.referrers_updated = len(ref_records)
            except Exception as exc:
                self.logger.warning("Could not fetch referrers for %s: %s", repo, exc)

        if hasattr(self.db_manager, "upsert_popular_path_records"):
            try:
                path_raw = self._fetch_popular_paths_data(repo, owner_type)
                path_records = [PopularPathRecord.from_github_entry(e) for e in (path_raw or [])]
                if path_records:
                    self.db_manager.upsert_popular_path_records(
                        repo, path_records, snapshot_date=snapshot_date, user_id=self.user_id
                    )
                result.paths_updated = len(path_records)
            except Exception as exc:
                self.logger.warning("Could not fetch popular paths for %s: %s", repo, exc)

        self.db_manager.update_tracked_repo(repo, user_id=self.user_id, error=None)
        self.logger.info("Update for %s completed successfully", repo)
        return result

    def update_all_repositories(self, quiet: bool = False) -> List[RepoSyncResult]:
        """Update all tracked repositories, isolating per-repo errors."""
        self.logger.info("Starting update for all repositories")

        try:
            tracked_repos = self.db_manager.get_tracked_repos(user_id=self.user_id)
        except TypeError:
            tracked_repos = self.db_manager.get_tracked_repos()

        if tracked_repos:
            repos_to_update = tracked_repos
        else:
            repos_to_update = [{"repo_name": repo, "owner_type": "user"} for repo in self.repos]

        results: List[RepoSyncResult] = []
        for repo_info in repos_to_update:
            repo_name = repo_info["repo_name"]
            owner_type = repo_info.get("owner_type", "user")
            try:
                if not quiet:
                    self.logger.info("Syncing %s (%s)...", repo_name, owner_type)
                res = self._update_repository(repo_name, owner_type)
                results.append(res)
            except Exception as exc:
                self.logger.error("Failed to update %s: %s", repo_name, exc)
                try:
                    self.db_manager.update_tracked_repo(
                        repo_name, user_id=self.user_id, error=str(exc)
                    )
                except Exception:
                    pass
                results.append(
                    RepoSyncResult(
                        repo=repo_name,
                        owner_type=owner_type,
                        success=False,
                        error=str(exc),
                    )
                )

        self.logger.info(
            "Finished updating %d repositories (%d succeeded, %d failed)",
            len(results),
            sum(1 for r in results if r.success),
            sum(1 for r in results if not r.success),
        )
        return results


def load_configuration(
    db_path: Optional[str] = None,
    env_file: Optional[str] = None,
) -> Tuple[str, str, List[str], str]:
    """Load configuration from environment variables, .env, or `gh` CLI OAuth keyring."""
    load_env(env_file=env_file)

    github_token, _ = resolve_github_token()
    if not github_token:
        raise ValueError(
            "No GitHub token found. Run `git-clone-stats auth login` (via gh CLI OAuth) "
            "or set GITHUB_TOKEN."
        )

    github_username, _ = resolve_github_username()
    if not github_username:
        raise ValueError(
            "No GitHub username found. Run `git-clone-stats auth login` or set GITHUB_USERNAME."
        )

    repos: List[str] = []
    resolved_db = resolve_database_path(db_path)
    return github_token, github_username, repos, resolved_db


def run_sync_detailed(
    db_path: Optional[str] = None,
    env_file: Optional[str] = None,
    quiet: bool = False,
) -> Tuple[bool, str, List[RepoSyncResult]]:
    """Run GitHub stats synchronization and return detailed per-repo results."""
    logger = logging.getLogger(__name__)
    try:
        load_env(env_file=env_file)
        resolved_db = resolve_database_path(db_path)

        from .db_factory import get_database_manager

        db_manager = get_database_manager(db_path=resolved_db)

        all_results: List[RepoSyncResult] = []
        with db_manager:
            db_manager.setup_database()

            # Sync single-user repos via env token or `gh` CLI OAuth keyring
            github_token, token_source = resolve_github_token()
            github_username, _ = resolve_github_username()
            ran_any_scope = False

            if github_token and github_username:
                ran_any_scope = True
                logger.debug("Syncing for %s using token from %s", github_username, token_source)
                tracker = GitHubStatsTracker(
                    github_token, github_username, [], db_manager, user_id=None
                )
                all_results.extend(tracker.update_all_repositories(quiet=quiet))

            # Also sync OAuth users if any exist in the database
            if hasattr(db_manager, "get_all_users"):
                oauth_users = db_manager.get_all_users()
                for user in oauth_users:
                    if not user.get("github_token") or not user.get("github_username"):
                        continue
                    ran_any_scope = True
                    tracker = GitHubStatsTracker(
                        user["github_token"],
                        user["github_username"],
                        [],
                        db_manager,
                        user_id=user["id"],
                    )
                    all_results.extend(tracker.update_all_repositories(quiet=quiet))

            if not ran_any_scope:
                raise ValueError(
                    "No credentials configured. Set GITHUB_TOKEN and GITHUB_USERNAME "
                    "(in environment or .env) or log in via GitHub OAuth."
                )

        failures = [r for r in all_results if not r.success]
        if failures:
            failed_names = ", ".join(r.repo for r in failures)
            msg = f"Sync finished with {len(failures)} error(s): {failed_names}"
            logger.error(msg)
            return False, msg, all_results

        msg = f"Synced {len(all_results)} repository(ies) successfully"
        logger.info(msg)
        return True, msg, all_results
    except Exception as e:
        logger.error("Application error: %s", e)
        return False, str(e), []


def run_sync(
    db_path: Optional[str] = None,
    env_file: Optional[str] = None,
    quiet: bool = False,
) -> Tuple[bool, str]:
    """Runs the GitHub stats synchronization."""
    success, message, _ = run_sync_detailed(db_path=db_path, env_file=env_file, quiet=quiet)
    return success, message


def main() -> int:
    """Main entry point of the application."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    try:
        success, _ = run_sync()
        return 0 if success else 1
    except KeyboardInterrupt:
        print("\nOperation cancelled by user")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
