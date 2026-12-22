#!/usr/bin/env python3
"""
Database adapter for server.py and CLI to query SQLite and Firestore uniformly.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional


def _normalize_user_id(user_id: Optional[int]) -> int:
    return int(user_id) if user_id is not None else 0


def _is_stale(last_sync: Optional[str], threshold_days: int = 7) -> bool:
    if not last_sync:
        return True
    try:
        parsed = datetime.fromisoformat(last_sync.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - parsed) > timedelta(days=threshold_days)
    except ValueError:
        return True


class DatabaseAdapter:
    """Base adapter interface for database read operations."""

    def get_stats_for_repo(
        self, repo_name: str, user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def get_all_repos_summary(
        self, user_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def get_repo_history(
        self,
        repo_name: str,
        history_type: str = "clones",
        days: int = 30,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def get_chart_data(
        self,
        days: int = 30,
        repo: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Dict[str, List[Any]]]:
        raise NotImplementedError

    def get_repo_traffic_sources(
        self, repo_name: str, user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        raise NotImplementedError


class SQLiteAdapter(DatabaseAdapter):
    """SQLite adapter for local database operations."""

    def __init__(self, db_manager: Any):
        self.db_manager = db_manager
        self.db_path = db_manager.db_path

    def _connect(self) -> sqlite3.Connection:
        if getattr(self.db_manager, "conn", None) is not None:
            return self.db_manager.conn
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def _run_with_conn(self, fn: Any) -> Any:
        existing = getattr(self.db_manager, "conn", None)
        if existing is not None:
            return fn(existing)
        conn = self._connect()
        try:
            return fn(conn)
        finally:
            conn.close()

    def get_stats_for_repo(
        self, repo_name: str, user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        uid = _normalize_user_id(user_id)

        def _query(conn: sqlite3.Connection) -> Dict[str, Any]:
            clone_row = conn.execute(
                "SELECT SUM(count) as total_clones, SUM(uniques) as total_unique_clones, "
                "SUM(CASE WHEN datetime(timestamp) >= datetime('now', '-14 days') THEN count ELSE 0 END) as recent_clones, "
                "SUM(CASE WHEN datetime(timestamp) >= datetime('now', '-14 days') THEN uniques ELSE 0 END) as recent_unique_clones, "
                "MIN(timestamp) as first_clone "
                "FROM clone_history WHERE repo = ? AND user_id = ?",
                (repo_name, uid),
            ).fetchone()

            view_row = conn.execute(
                "SELECT SUM(count) as total_views, SUM(uniques) as total_unique_views, "
                "SUM(CASE WHEN datetime(timestamp) >= datetime('now', '-14 days') THEN count ELSE 0 END) as recent_views, "
                "SUM(CASE WHEN datetime(timestamp) >= datetime('now', '-14 days') THEN uniques ELSE 0 END) as recent_unique_views, "
                "MIN(timestamp) as first_view "
                "FROM view_history WHERE repo = ? AND user_id = ?",
                (repo_name, uid),
            ).fetchone()

            tracked_row = conn.execute(
                "SELECT last_sync, owner_type, last_sync_error FROM tracked_repos "
                "WHERE repo_name = ? AND user_id = ?",
                (repo_name, uid),
            ).fetchone()

            meta_row = conn.execute(
                "SELECT star_count, forks_count, open_issues_count FROM repo_stars "
                "WHERE repo = ? AND user_id = ?",
                (repo_name, uid),
            ).fetchone()

            first_candidates = [
                ts for ts in (clone_row["first_clone"], view_row["first_view"]) if ts
            ]
            first_collected = min(first_candidates) if first_candidates else None
            last_sync = tracked_row["last_sync"] if tracked_row else None

            return {
                "repo": repo_name,
                "owner_type": tracked_row["owner_type"] if tracked_row else "user",
                "total_clones": clone_row["total_clones"] or 0,
                "total_unique_clones": clone_row["total_unique_clones"] or 0,
                "total_views": view_row["total_views"] or 0,
                "total_unique_views": view_row["total_unique_views"] or 0,
                "last_14_days_clones": clone_row["recent_clones"] or 0,
                "last_14_days_unique_clones": clone_row["recent_unique_clones"] or 0,
                "last_14_days_views": view_row["recent_views"] or 0,
                "last_14_days_unique_views": view_row["recent_unique_views"] or 0,
                "star_count": meta_row["star_count"] if meta_row else 0,
                "forks_count": meta_row["forks_count"] if meta_row else 0,
                "open_issues_count": meta_row["open_issues_count"] if meta_row else 0,
                "last_updated": last_sync,
                "last_sync_error": tracked_row["last_sync_error"] if tracked_row else None,
                "stale": _is_stale(last_sync),
                "first_collected": first_collected,
            }

        return self._run_with_conn(_query)

    def get_all_repos_summary(
        self, user_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        uid = _normalize_user_id(user_id)

        def _query(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
            cursor = conn.execute(
                """
                SELECT
                    tr.repo_name,
                    COALESCE(tr.owner_type, 'user') as owner_type,
                    tr.last_sync as last_updated,
                    tr.last_sync_error,
                    COALESCE(cs.total_clones, 0) as total_clones,
                    COALESCE(cs.total_unique_clones, 0) as total_unique_clones,
                    COALESCE(vs.total_views, 0) as total_views,
                    COALESCE(vs.total_unique_views, 0) as total_unique_views,
                    COALESCE(cs.last_14_days_clones, 0) as last_14_days_clones,
                    COALESCE(cs.last_14_days_unique_clones, 0) as last_14_days_unique_clones,
                    COALESCE(vs.last_14_days_views, 0) as last_14_days_views,
                    COALESCE(vs.last_14_days_unique_views, 0) as last_14_days_unique_views,
                    COALESCE(rs.star_count, 0) as star_count,
                    COALESCE(rs.forks_count, 0) as forks_count,
                    COALESCE(rs.open_issues_count, 0) as open_issues_count,
                    cs.first_clone_timestamp,
                    vs.first_view_timestamp
                FROM tracked_repos tr
                LEFT JOIN (
                    SELECT
                        repo,
                        SUM(count) as total_clones,
                        SUM(uniques) as total_unique_clones,
                        SUM(CASE WHEN datetime(timestamp) >= datetime('now', '-14 days') THEN count ELSE 0 END) as last_14_days_clones,
                        SUM(CASE WHEN datetime(timestamp) >= datetime('now', '-14 days') THEN uniques ELSE 0 END) as last_14_days_unique_clones,
                        MIN(timestamp) as first_clone_timestamp
                    FROM clone_history
                    WHERE user_id = ?
                    GROUP BY repo
                ) cs ON tr.repo_name = cs.repo
                LEFT JOIN (
                    SELECT
                        repo,
                        SUM(count) as total_views,
                        SUM(uniques) as total_unique_views,
                        SUM(CASE WHEN datetime(timestamp) >= datetime('now', '-14 days') THEN count ELSE 0 END) as last_14_days_views,
                        SUM(CASE WHEN datetime(timestamp) >= datetime('now', '-14 days') THEN uniques ELSE 0 END) as last_14_days_unique_views,
                        MIN(timestamp) as first_view_timestamp
                    FROM view_history
                    WHERE user_id = ?
                    GROUP BY repo
                ) vs ON tr.repo_name = vs.repo
                LEFT JOIN repo_stars rs ON tr.repo_name = rs.repo AND rs.user_id = ?
                WHERE tr.is_active = 1 AND tr.user_id = ?
                ORDER BY tr.repo_name
                """,
                (uid, uid, uid, uid),
            )

            results: List[Dict[str, Any]] = []
            for row in cursor:
                first_candidates = [
                    ts
                    for ts in (row["first_clone_timestamp"], row["first_view_timestamp"])
                    if ts
                ]
                first_collected = min(first_candidates) if first_candidates else None
                last_updated = row["last_updated"]
                results.append(
                    {
                        "repo": row["repo_name"],
                        "owner_type": row["owner_type"],
                        "total_clones": row["total_clones"],
                        "total_unique_clones": row["total_unique_clones"],
                        "total_views": row["total_views"],
                        "total_unique_views": row["total_unique_views"],
                        "last_14_days_clones": row["last_14_days_clones"],
                        "last_14_days_unique_clones": row["last_14_days_unique_clones"],
                        "last_14_days_views": row["last_14_days_views"],
                        "last_14_days_unique_views": row["last_14_days_unique_views"],
                        "star_count": row["star_count"],
                        "forks_count": row["forks_count"],
                        "open_issues_count": row["open_issues_count"],
                        "last_updated": last_updated,
                        "last_sync_error": row["last_sync_error"],
                        "stale": _is_stale(last_updated),
                        "first_collected": first_collected,
                    }
                )
            return results

        return self._run_with_conn(_query)

    def get_repo_history(
        self,
        repo_name: str,
        history_type: str = "clones",
        days: int = 30,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        uid = _normalize_user_id(user_id)
        table = "clone_history" if history_type == "clones" else "view_history"

        def _query(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
            if days and days > 0:
                cursor = conn.execute(
                    f"SELECT timestamp, count, uniques FROM {table} "
                    "WHERE repo = ? AND user_id = ? "
                    "AND datetime(timestamp) >= datetime('now', ?) "
                    "ORDER BY timestamp ASC",
                    (repo_name, uid, f"-{int(days)} days"),
                )
            else:
                cursor = conn.execute(
                    f"SELECT timestamp, count, uniques FROM {table} "
                    "WHERE repo = ? AND user_id = ? ORDER BY timestamp ASC",
                    (repo_name, uid),
                )
            return [
                {
                    "timestamp": row["timestamp"],
                    "count": row["count"],
                    "uniques": row["uniques"],
                }
                for row in cursor
            ]

        return self._run_with_conn(_query)

    def get_chart_data(
        self,
        days: int = 30,
        repo: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Dict[str, List[Any]]]:
        uid = _normalize_user_id(user_id)

        def _query(conn: sqlite3.Connection) -> Dict[str, Dict[str, List[Any]]]:
            if repo:
                repo_names = [repo]
            else:
                rows = conn.execute(
                    "SELECT repo_name FROM tracked_repos WHERE is_active = 1 AND user_id = ? "
                    "ORDER BY repo_name",
                    (uid,),
                ).fetchall()
                repo_names = [r["repo_name"] for r in rows]

            chart_data: Dict[str, Dict[str, List[Any]]] = {}
            for repo_name in repo_names:
                clones = self.get_repo_history(repo_name, "clones", days=days, user_id=uid)
                views = self.get_repo_history(repo_name, "views", days=days, user_id=uid)

                clone_by_date = {r["timestamp"][:10]: r for r in clones}
                view_by_date = {r["timestamp"][:10]: r for r in views}
                all_dates = sorted(set(clone_by_date.keys()) | set(view_by_date.keys()))

                clone_counts = [clone_by_date.get(d, {}).get("count", 0) for d in all_dates]
                unique_clones = [clone_by_date.get(d, {}).get("uniques", 0) for d in all_dates]
                view_counts = [view_by_date.get(d, {}).get("count", 0) for d in all_dates]
                unique_views = [view_by_date.get(d, {}).get("uniques", 0) for d in all_dates]

                chart_data[repo_name] = {
                    "labels": all_dates,
                    "clones": clone_counts,
                    "unique_clones": unique_clones,
                    "uniques": unique_clones,
                    "views": view_counts,
                    "unique_views": unique_views,
                }
            return chart_data

        return self._run_with_conn(_query)

    def get_repo_traffic_sources(
        self, repo_name: str, user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        uid = _normalize_user_id(user_id)

        def _query(conn: sqlite3.Connection) -> Dict[str, Any]:
            latest_ref_row = conn.execute(
                "SELECT MAX(snapshot_date) as d FROM referrer_snapshots "
                "WHERE repo = ? AND user_id = ?",
                (repo_name, uid),
            ).fetchone()
            ref_date = latest_ref_row["d"] if latest_ref_row else None
            referrers: List[Dict[str, Any]] = []
            if ref_date:
                rows = conn.execute(
                    "SELECT referrer, count, uniques FROM referrer_snapshots "
                    "WHERE repo = ? AND user_id = ? AND snapshot_date = ? "
                    "ORDER BY count DESC",
                    (repo_name, uid, ref_date),
                ).fetchall()
                referrers = [dict(r) for r in rows]

            latest_path_row = conn.execute(
                "SELECT MAX(snapshot_date) as d FROM popular_path_snapshots "
                "WHERE repo = ? AND user_id = ?",
                (repo_name, uid),
            ).fetchone()
            path_date = latest_path_row["d"] if latest_path_row else None
            popular_paths: List[Dict[str, Any]] = []
            if path_date:
                rows = conn.execute(
                    "SELECT path, title, count, uniques FROM popular_path_snapshots "
                    "WHERE repo = ? AND user_id = ? AND snapshot_date = ? "
                    "ORDER BY count DESC",
                    (repo_name, uid, path_date),
                ).fetchall()
                popular_paths = [dict(r) for r in rows]

            return {
                "repo": repo_name,
                "referrers_snapshot_date": ref_date,
                "referrers": referrers,
                "paths_snapshot_date": path_date,
                "popular_paths": popular_paths,
            }

        return self._run_with_conn(_query)


class FirestoreAdapter(DatabaseAdapter):
    """Firestore adapter for cloud database operations."""

    def __init__(self, db_manager: Any):
        self.db_manager = db_manager

    def get_stats_for_repo(
        self, repo_name: str, user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        clone_history = self.db_manager.get_clone_history(repo_name, days=0, user_id=user_id)
        view_history = self.db_manager.get_view_history(repo_name, days=0, user_id=user_id)
        recent_clones = self.db_manager.get_clone_history(repo_name, days=14, user_id=user_id)
        recent_views = self.db_manager.get_view_history(repo_name, days=14, user_id=user_id)
        meta = (
            self.db_manager.get_repo_metadata(repo_name, user_id=user_id)
            if hasattr(self.db_manager, "get_repo_metadata")
            else {}
        )

        timestamps = [r["timestamp"] for r in clone_history + view_history if r.get("timestamp")]
        first_collected = min(timestamps) if timestamps else None
        agg_data = self.db_manager.get_aggregated_data(repo_name) or {}

        return {
            "repo": repo_name,
            "owner_type": "user",
            "total_clones": sum(r.get("count", 0) for r in clone_history),
            "total_unique_clones": sum(r.get("uniques", 0) for r in clone_history),
            "total_views": sum(r.get("count", 0) for r in view_history),
            "total_unique_views": sum(r.get("uniques", 0) for r in view_history),
            "last_14_days_clones": sum(r.get("count", 0) for r in recent_clones),
            "last_14_days_unique_clones": sum(r.get("uniques", 0) for r in recent_clones),
            "last_14_days_views": sum(r.get("count", 0) for r in recent_views),
            "last_14_days_unique_views": sum(r.get("uniques", 0) for r in recent_views),
            "star_count": meta.get("star_count", 0),
            "forks_count": meta.get("forks_count", 0),
            "open_issues_count": meta.get("open_issues_count", 0),
            "last_updated": agg_data.get("last_updated"),
            "last_sync_error": None,
            "stale": _is_stale(agg_data.get("last_updated")),
            "first_collected": first_collected,
        }

    def get_all_repos_summary(
        self, user_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        repos = self.db_manager.get_tracked_repos(user_id=user_id)
        results: List[Dict[str, Any]] = []
        for repo_info in repos:
            repo_name = (
                repo_info["repo_name"] if isinstance(repo_info, dict) else str(repo_info)
            )
            stats = self.get_stats_for_repo(repo_name, user_id=user_id)
            if isinstance(repo_info, dict):
                stats["owner_type"] = repo_info.get("owner_type", "user")
                if repo_info.get("last_sync"):
                    stats["last_updated"] = repo_info["last_sync"]
                    stats["stale"] = _is_stale(repo_info["last_sync"])
                stats["last_sync_error"] = repo_info.get("last_sync_error")
            results.append(stats)
        return sorted(results, key=lambda x: x["repo"])

    def get_repo_history(
        self,
        repo_name: str,
        history_type: str = "clones",
        days: int = 30,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        if history_type == "clones":
            history = self.db_manager.get_clone_history(repo_name, days=days, user_id=user_id)
        else:
            history = self.db_manager.get_view_history(repo_name, days=days, user_id=user_id)
        return [
            {
                "timestamp": record["timestamp"],
                "count": record["count"],
                "uniques": record["uniques"],
            }
            for record in history
        ]

    def get_chart_data(
        self,
        days: int = 30,
        repo: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Dict[str, List[Any]]]:
        if repo:
            repo_names = [repo]
        else:
            repo_names = [
                r["repo_name"] if isinstance(r, dict) else str(r)
                for r in self.db_manager.get_tracked_repos(user_id=user_id)
            ]

        chart_data: Dict[str, Dict[str, List[Any]]] = {}
        for repo_name in repo_names:
            clones = self.get_repo_history(repo_name, "clones", days=days, user_id=user_id)
            views = self.get_repo_history(repo_name, "views", days=days, user_id=user_id)
            clone_by_date = {r["timestamp"][:10]: r for r in clones}
            view_by_date = {r["timestamp"][:10]: r for r in views}
            all_dates = sorted(set(clone_by_date.keys()) | set(view_by_date.keys()))
            unique_clones = [clone_by_date.get(d, {}).get("uniques", 0) for d in all_dates]
            chart_data[repo_name] = {
                "labels": all_dates,
                "clones": [clone_by_date.get(d, {}).get("count", 0) for d in all_dates],
                "unique_clones": unique_clones,
                "uniques": unique_clones,
                "views": [view_by_date.get(d, {}).get("count", 0) for d in all_dates],
                "unique_views": [view_by_date.get(d, {}).get("uniques", 0) for d in all_dates],
            }
        return chart_data

    def get_repo_traffic_sources(
        self, repo_name: str, user_id: Optional[int] = None
    ) -> Dict[str, Any]:
        referrers = self.db_manager.get_latest_referrers(repo_name, user_id=user_id)
        paths = self.db_manager.get_latest_popular_paths(repo_name, user_id=user_id)
        return {
            "repo": repo_name,
            "referrers_snapshot_date": referrers[0].get("snapshot_date") if referrers else None,
            "referrers": referrers,
            "paths_snapshot_date": paths[0].get("snapshot_date") if paths else None,
            "popular_paths": paths,
        }


def get_database_adapter(db_manager: Any) -> DatabaseAdapter:
    """Return appropriate database adapter based on the manager type."""
    if hasattr(db_manager, "db"):
        return FirestoreAdapter(db_manager)
    return SQLiteAdapter(db_manager)
