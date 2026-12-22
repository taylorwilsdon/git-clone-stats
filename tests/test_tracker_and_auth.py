"""Tests for GitHubStatsTracker error isolation/retries, OAuth security, and Firestore fixes."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import os
import requests

from git_clone_stats.app import DatabaseManager, GitHubStatsTracker
from git_clone_stats.auth import GitHubOAuth
from git_clone_stats.config import resolve_github_token, resolve_github_username
from git_clone_stats.firestore_db import FirestoreDatabaseManager
from git_clone_stats.server_db_adapter import FirestoreAdapter
from git_clone_stats.session import SessionManager


def _mock_response(status_code=200, json_data=None, headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {"X-RateLimit-Remaining": "4999"}
    resp.json.return_value = json_data if json_data is not None else {}
    if status_code >= 400:
        err = requests.HTTPError(f"HTTP {status_code}", response=resp)
        resp.raise_for_status.side_effect = err
    else:
        resp.raise_for_status.return_value = None
    return resp


class TestTrackerAndAuth(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "tracker.db")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_tracker_isolates_repo_failures_and_captures_extra_metrics(self):
        with DatabaseManager(self.db_path) as db:
            db.setup_database()
            db.add_tracked_repo("broken-repo", owner_type="user")
            db.add_tracked_repo("healthy-repo", owner_type="org")

            tracker = GitHubStatsTracker(
                github_token="tok",
                github_username="alice",
                repos=[],
                db_manager=db,
                github_org="acme",
                max_retries=2,
                backoff_base=0.0,
            )

            def fake_get(url, timeout=30):
                if "alice/broken-repo" in url:
                    return _mock_response(404)
                if url.endswith("/traffic/clones"):
                    return _mock_response(
                        200,
                        {"clones": [{"timestamp": "2026-12-21T00:00:00Z", "count": 9, "uniques": 4}]},
                    )
                if url.endswith("/traffic/views"):
                    return _mock_response(
                        200,
                        {"views": [{"timestamp": "2026-12-21T00:00:00Z", "count": 30, "uniques": 15}]},
                    )
                if url.endswith("/traffic/popular/referrers"):
                    return _mock_response(
                        200, [{"referrer": "news.ycombinator.com", "count": 20, "uniques": 18}]
                    )
                if url.endswith("/traffic/popular/paths"):
                    return _mock_response(
                        200,
                        [{"path": "/acme/healthy-repo", "title": "Healthy", "count": 25, "uniques": 12}],
                    )
                if url.endswith("/repos/acme/healthy-repo"):
                    return _mock_response(
                        200, {"stargazers_count": 123, "forks_count": 17, "open_issues_count": 2}
                    )
                raise AssertionError(f"Unexpected URL: {url}")

            tracker.session.get = MagicMock(side_effect=fake_get)
            results = tracker.update_all_repositories(quiet=True)

            self.assertEqual(len(results), 2)
            by_repo = {r.repo: r for r in results}
            self.assertFalse(by_repo["broken-repo"].success)
            self.assertTrue(by_repo["healthy-repo"].success)
            self.assertEqual(by_repo["healthy-repo"].stars, 123)
            self.assertEqual(by_repo["healthy-repo"].forks, 17)
            self.assertEqual(by_repo["healthy-repo"].referrers_updated, 1)
            self.assertEqual(by_repo["healthy-repo"].paths_updated, 1)

            tracked = {r["repo_name"]: r for r in db.get_tracked_repos()}
            self.assertIsNotNone(tracked["broken-repo"]["last_sync_error"])
            self.assertIsNone(tracked["healthy-repo"]["last_sync_error"])

    def test_tracker_retries_transient_503(self):
        with DatabaseManager(self.db_path) as db:
            db.setup_database()
            tracker = GitHubStatsTracker(
                "tok", "alice", [], db, max_retries=3, backoff_base=0.0
            )
            tracker.session.get = MagicMock(
                side_effect=[
                    _mock_response(503),
                    _mock_response(200, {"stargazers_count": 5}),
                ]
            )
            data = tracker._fetch_repo_metadata("demo")
            self.assertEqual(data["stargazers_count"], 5)
            self.assertEqual(tracker.session.get.call_count, 2)

    def test_oauth_state_and_user_id_session_handling(self):
        sm = SessionManager(secret_key="test-secret-key-for-unit-tests")
        state = sm.create_state_token(ttl_seconds=60)
        self.assertTrue(sm.validate_state_token(state))
        self.assertFalse(sm.validate_state_token("tampered-state"))
        self.assertFalse(sm.validate_state_token(None))

        oauth = GitHubOAuth(client_id="cid", client_secret="csec")
        oauth.session_manager = sm
        cookie_val = oauth.create_user_session(
            {"id": 999999, "user_id": 7, "login": "taylor", "name": "Taylor"}
        )
        parsed = sm.get_session(cookie_val)
        self.assertEqual(parsed["user_id"], 7)
        self.assertEqual(parsed["github_id"], 999999)

        insecure_hdr = sm.create_cookie_header(cookie_val, secure=False)
        secure_hdr = sm.create_cookie_header(cookie_val, secure=True)
        self.assertNotIn("Secure", insecure_hdr)
        self.assertIn("Secure", secure_hdr)

    def test_gh_cli_oauth_token_resolution(self):
        with patch.dict(os.environ, {"GITHUB_TOKEN": "gh", "GITHUB_USERNAME": ""}, clear=False):
            with patch("git_clone_stats.config.get_gh_cli_token", return_value="gho_fake_token"), \
                 patch("git_clone_stats.config.get_gh_cli_username", return_value="taylorwilsdon"):
                token, src = resolve_github_token()
                user, usrc = resolve_github_username()
                self.assertEqual((token, src), ("gho_fake_token", "gh-cli"))
                self.assertEqual((user, usrc), ("taylorwilsdon", "gh-cli"))

        with patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_explicit", "GITHUB_USERNAME": "alice"}, clear=False):
            token, src = resolve_github_token()
            user, usrc = resolve_github_username()
            self.assertEqual((token, src), ("ghp_explicit", "env"))
            self.assertEqual((user, usrc), ("alice", "env"))

        # Ensure `gh auth token` subprocess strips GITHUB_TOKEN/GH_TOKEN from env
        from git_clone_stats.config import _gh_clean_env

        with patch.dict(os.environ, {"GITHUB_TOKEN": "gh", "GH_TOKEN": "gh"}, clear=False):
            cleaned = _gh_clean_env()
            self.assertNotIn("GITHUB_TOKEN", cleaned)
            self.assertNotIn("GH_TOKEN", cleaned)

    def test_firestore_cutoff_and_adapter_dict_handling(self):
        """Verify Firestore history subtracts timedelta(days) and adapter reads dict repos."""
        now = datetime.now(timezone.utc)
        five_days_ago = (now - timedelta(days=5)).isoformat().replace("+00:00", "Z")
        sixty_days_ago = (now - timedelta(days=60)).isoformat().replace("+00:00", "Z")

        class FakeDoc:
            def __init__(self, doc_id, data):
                self.id = doc_id
                self._data = data
                self.exists = data is not None

            def to_dict(self):
                return self._data

        class FakeQuery:
            def __init__(self, docs):
                self._docs = docs

            def where(self, field, op, value):
                filtered = []
                for d in self._docs:
                    val = d.to_dict().get(field)
                    if op == "==" and val == value:
                        filtered.append(d)
                    elif op == ">=" and val is not None and val >= value:
                        filtered.append(d)
                return FakeQuery(filtered)

            def order_by(self, field):
                return FakeQuery(sorted(self._docs, key=lambda d: d.to_dict().get(field, "")))

            def stream(self):
                return iter(self._docs)

        class FakeCollection(FakeQuery):
            def document(self, doc_id):
                for d in self._docs:
                    if d.id == doc_id:
                        return MagicMock(get=MagicMock(return_value=d))
                return MagicMock(get=MagicMock(return_value=FakeDoc(doc_id, None)))

        collections = {
            "tracked_repos": FakeCollection(
                [FakeDoc("0__demo", {"repo_name": "demo", "is_active": True, "owner_type": "org", "user_id": 0})]
            ),
            "clone_history": FakeCollection(
                [
                    FakeDoc("1", {"repo": "demo", "timestamp": five_days_ago, "count": 8, "uniques": 3, "user_id": 0}),
                    FakeDoc("2", {"repo": "demo", "timestamp": sixty_days_ago, "count": 4, "uniques": 2, "user_id": 0}),
                ]
            ),
            "view_history": FakeCollection([]),
            "repo_stars": FakeCollection([FakeDoc("0__demo", {"repo": "demo", "star_count": 10, "forks_count": 2})]),
            "aggregated_data": FakeCollection([]),
        }
        fake_client = MagicMock()
        fake_client.collection.side_effect = lambda name: collections[name]

        fs_mgr = FirestoreDatabaseManager(client=fake_client)
        recent = fs_mgr.get_clone_history("demo", days=14)
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["count"], 8)

        adapter = FirestoreAdapter(fs_mgr)
        summary = adapter.get_all_repos_summary()
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["repo"], "demo")
        self.assertEqual(summary[0]["owner_type"], "org")
        self.assertEqual(summary[0]["total_clones"], 12)
        self.assertEqual(summary[0]["last_14_days_clones"], 8)


if __name__ == "__main__":
    unittest.main()
