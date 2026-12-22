"""Tests for SQLite schema setup, legacy migration, multi-user isolation, and adapters."""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from git_clone_stats.app import DatabaseManager
from git_clone_stats.models import CloneRecord, PopularPathRecord, ReferrerRecord, ViewRecord
from git_clone_stats.server_db_adapter import SQLiteAdapter


class TestDatabaseManager(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "test.db")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_fresh_database_setup_succeeds(self):
        """Fresh DB setup must not fail with SQLite expression PRIMARY KEY errors."""
        with DatabaseManager(self.db_path) as db:
            db.setup_database()
            self.assertTrue(db.add_tracked_repo("alpha", owner_type="user"))
            self.assertTrue(db.add_tracked_repo("beta", owner_type="org"))

            repos = db.get_tracked_repos()
            self.assertEqual(
                [(r["repo_name"], r["owner_type"]) for r in repos],
                [("alpha", "user"), ("beta", "org")],
            )

    def test_legacy_database_migration_preserves_all_data(self):
        """Migrating an existing v1.0.6 / nullable-user_id DB preserves every row."""
        conn = sqlite3.connect(self.db_path)
        with conn:
            conn.execute(
                """
                CREATE TABLE clone_history (
                    repo TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    count INTEGER NOT NULL,
                    uniques INTEGER NOT NULL,
                    user_id INTEGER,
                    PRIMARY KEY (repo, timestamp)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE view_history (
                    repo TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    count INTEGER NOT NULL,
                    uniques INTEGER NOT NULL,
                    user_id INTEGER,
                    PRIMARY KEY (repo, timestamp)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE tracked_repos (
                    repo_name TEXT PRIMARY KEY,
                    added_at TEXT NOT NULL,
                    is_active INTEGER DEFAULT 1,
                    last_sync TEXT,
                    owner_type TEXT DEFAULT 'user',
                    user_id INTEGER
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE repo_stars (
                    repo TEXT PRIMARY KEY,
                    star_count INTEGER NOT NULL,
                    last_updated TEXT NOT NULL,
                    user_id INTEGER
                )
                """
            )
            conn.execute(
                "INSERT INTO tracked_repos (repo_name, added_at, is_active, last_sync, owner_type, user_id) "
                "VALUES ('mcpo', '2025-07-01T00:00:00Z', 1, '2026-11-13T00:00:00Z', 'org', NULL)"
            )
            conn.execute(
                "INSERT INTO clone_history (repo, timestamp, count, uniques, user_id) "
                "VALUES ('mcpo', '2026-11-10T00:00:00Z', 42, 19, NULL)"
            )
            conn.execute(
                "INSERT INTO view_history (repo, timestamp, count, uniques, user_id) "
                "VALUES ('mcpo', '2026-11-10T00:00:00Z', 100, 55, NULL)"
            )
            conn.execute(
                "INSERT INTO repo_stars (repo, star_count, last_updated, user_id) "
                "VALUES ('mcpo', 250, '2026-11-13T00:00:00Z', NULL)"
            )
        conn.close()

        with DatabaseManager(self.db_path) as db:
            db.setup_database()
            adapter = SQLiteAdapter(db)
            summary = adapter.get_all_repos_summary()
            self.assertEqual(len(summary), 1)
            row = summary[0]
            self.assertEqual(row["repo"], "mcpo")
            self.assertEqual(row["owner_type"], "org")
            self.assertEqual(row["total_clones"], 42)
            self.assertEqual(row["total_views"], 100)
            self.assertEqual(row["star_count"], 250)
            self.assertEqual(row["forks_count"], 0)

    def test_multi_user_isolation_and_export_import_roundtrip(self):
        with DatabaseManager(self.db_path) as db:
            db.setup_database()
            db.add_tracked_repo("shared-name", owner_type="org", user_id=1)
            db.add_tracked_repo("shared-name", owner_type="user", user_id=2)

            db.upsert_clone_records(
                "shared-name",
                [CloneRecord(count=10, timestamp="2026-12-20T00:00:00Z", uniques=5)],
                user_id=1,
            )
            db.upsert_clone_records(
                "shared-name",
                [CloneRecord(count=99, timestamp="2026-12-20T00:00:00Z", uniques=44)],
                user_id=2,
            )
            db.update_repo_metadata("shared-name", star_count=12, forks_count=3, user_id=1)
            db.upsert_referrer_records(
                "shared-name",
                [ReferrerRecord(referrer="github.com", count=50, uniques=20)],
                snapshot_date="2026-12-20",
                user_id=1,
            )
            db.upsert_popular_path_records(
                "shared-name",
                [PopularPathRecord(path="/u/shared-name", title="Home", count=80, uniques=30)],
                snapshot_date="2026-12-20",
                user_id=1,
            )

            adapter = SQLiteAdapter(db)
            u1 = adapter.get_all_repos_summary(user_id=1)
            u2 = adapter.get_all_repos_summary(user_id=2)
            self.assertEqual(u1[0]["total_clones"], 10)
            self.assertEqual(u1[0]["forks_count"], 3)
            self.assertEqual(u2[0]["total_clones"], 99)

            sources = adapter.get_repo_traffic_sources("shared-name", user_id=1)
            self.assertEqual(sources["referrers"][0]["referrer"], "github.com")
            self.assertEqual(sources["popular_paths"][0]["path"], "/u/shared-name")
            self.assertEqual(
                adapter.get_repo_traffic_sources("shared-name", user_id=2)["referrers"], []
            )

            exported = db.export_database(user_id=1)

        # Import into a fresh DB and verify owner_type, forks, referrers, paths survive
        db2_path = str(Path(self.tmpdir.name) / "imported.db")
        with DatabaseManager(db2_path) as db2:
            db2.setup_database()
            self.assertTrue(db2.import_database(exported, replace_existing=True))
            adapter2 = SQLiteAdapter(db2)
            summary = adapter2.get_all_repos_summary()
            self.assertEqual(summary[0]["owner_type"], "org")
            self.assertEqual(summary[0]["total_clones"], 10)
            self.assertEqual(summary[0]["forks_count"], 3)
            sources2 = adapter2.get_repo_traffic_sources("shared-name")
            self.assertEqual(len(sources2["referrers"]), 1)
            self.assertEqual(len(sources2["popular_paths"]), 1)

    def test_history_days_zero_and_chart_data_alignment(self):
        now = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        old_ts = (now - timedelta(days=120)).isoformat().replace("+00:00", "Z")
        recent_ts = (now - timedelta(days=2)).isoformat().replace("+00:00", "Z")
        view_only_ts = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")

        with DatabaseManager(self.db_path) as db:
            db.setup_database()
            db.add_tracked_repo("demo")
            db.upsert_clone_records(
                "demo",
                [
                    CloneRecord(count=5, timestamp=old_ts, uniques=2),
                    CloneRecord(count=7, timestamp=recent_ts, uniques=4),
                ],
            )
            db.upsert_view_records(
                "demo",
                [ViewRecord(count=20, timestamp=view_only_ts, uniques=10)],
            )

            adapter = SQLiteAdapter(db)
            all_time = adapter.get_repo_history("demo", "clones", days=0)
            self.assertEqual(len(all_time), 2)

            last_30 = adapter.get_repo_history("demo", "clones", days=30)
            self.assertEqual(len(last_30), 1)
            self.assertEqual(last_30[0]["count"], 7)

            charts = adapter.get_chart_data(days=30, repo="demo")
            series = charts["demo"]
            self.assertEqual(series["labels"], [recent_ts[:10], view_only_ts[:10]])
            self.assertEqual(series["clones"], [7, 0])
            self.assertEqual(series["unique_clones"], [4, 0])
            self.assertEqual(series["views"], [0, 20])
            self.assertEqual(series["unique_views"], [0, 10])


if __name__ == "__main__":
    unittest.main()
