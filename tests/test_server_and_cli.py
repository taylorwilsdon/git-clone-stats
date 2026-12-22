"""Integration tests for HTTP server endpoints, CLI commands, and scheduler generation."""

import io
import json
import os
import plistlib
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace

from git_clone_stats.app import DatabaseManager
from git_clone_stats.cli import main as cli_main
from git_clone_stats.config import parse_sync_interval
from git_clone_stats.models import CloneRecord, PopularPathRecord, ReferrerRecord, ViewRecord
from git_clone_stats.scheduler import (
    build_cron_line,
    build_launchd_plist,
    build_systemd_units,
    parse_clock_time,
    render_launchd_plist_xml,
)
from git_clone_stats.server import StatsRequestHandler


class _FakeSocket:
    """In-memory socket for testing BaseHTTPRequestHandler without binding ports."""

    def __init__(self, raw_request: bytes):
        self._in = io.BytesIO(raw_request)
        self._out = io.BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        return self._in if "r" in mode else self._out

    def sendall(self, data: bytes) -> None:
        self._out.write(data)

    def close(self) -> None:
        pass

    @property
    def raw_response(self) -> bytes:
        return self._out.getvalue()


class _SilentHandler(StatsRequestHandler):
    def log_message(self, format, *args):
        pass


class TestServerEndpoints(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "server.db")

        self._saved_env = {
            k: os.environ.get(k)
            for k in (
                "GITHUB_TOKEN",
                "GITHUB_USERNAME",
                "GITHUB_ORG",
                "GITHUB_CLIENT_ID",
                "GITHUB_CLIENT_SECRET",
            )
        }
        os.environ["GITHUB_TOKEN"] = "test-token"
        os.environ["GITHUB_USERNAME"] = "taylor"
        os.environ["GITHUB_ORG"] = "myorg"
        os.environ.pop("GITHUB_CLIENT_ID", None)
        os.environ.pop("GITHUB_CLIENT_SECRET", None)

        today_ts = (
            datetime.now(timezone.utc)
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )
        with DatabaseManager(self.db_path) as db:
            db.setup_database()
            db.add_tracked_repo("my-repo", owner_type="user")
            db.upsert_clone_records("my-repo", [CloneRecord(count=15, timestamp=today_ts, uniques=6)])
            db.upsert_view_records("my-repo", [ViewRecord(count=40, timestamp=today_ts, uniques=20)])
            db.update_repo_metadata("my-repo", star_count=55, forks_count=9)
            db.upsert_referrer_records(
                "my-repo", [ReferrerRecord(referrer="google.com", count=18, uniques=12)]
            )
            db.upsert_popular_path_records(
                "my-repo", [PopularPathRecord(path="/taylor/my-repo", title="Repo", count=25, uniques=14)]
            )
            db.update_tracked_repo("my-repo")

        self.fake_server = SimpleNamespace(db_path=self.db_path)

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmpdir.cleanup()

    def _request(self, method: str, path: str, body: bytes = b"", headers: dict = None):
        hdrs = {"Host": "localhost:8000"}
        if body:
            hdrs["Content-Length"] = str(len(body))
            hdrs.setdefault("Content-Type", "application/json")
        if headers:
            hdrs.update(headers)
        header_blob = "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
        raw_req = f"{method} {path} HTTP/1.1\r\n{header_blob}\r\n".encode("utf-8") + body

        sock = _FakeSocket(raw_req)
        _SilentHandler(sock, ("127.0.0.1", 55555), self.fake_server)

        raw_resp = sock.raw_response
        head, _, resp_body = raw_resp.partition(b"\r\n\r\n")
        status_line, _, header_bytes = head.partition(b"\r\n")
        status_code = int(status_line.split()[1])
        parsed_headers = dict(BytesParser().parsebytes(header_bytes).items())
        return status_code, parsed_headers, resp_body.decode("utf-8")

    def test_health_stats_charts_sources_badges_and_backup(self):
        status, _, body = self._request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "ok")

        status, headers, fav = self._request("GET", "/favicon.ico")
        self.assertEqual(status, 200)
        self.assertIn("image/svg+xml", headers.get("Content-Type", ""))
        self.assertIn("<svg", fav)

        status, _, body = self._request("GET", "/api/stats")
        self.assertEqual(status, 200)
        stats = json.loads(body)
        self.assertTrue(stats["success"])
        self.assertEqual(stats["stats"][0]["total_clones"], 15)
        self.assertEqual(stats["stats"][0]["forks_count"], 9)
        self.assertFalse(stats["stats"][0]["stale"])

        # Both /api/chart-data and legacy /chart-data work with days=0 and filtered repo
        for endpoint in ("/api/chart-data?days=0", "/chart-data?days=30&repo=my-repo"):
            status, _, body = self._request("GET", endpoint)
            self.assertEqual(status, 200)
            chart = json.loads(body)["chart_data"]["my-repo"]
            self.assertEqual(chart["clones"], [15])
            self.assertEqual(chart["unique_clones"], [6])
            self.assertEqual(chart["views"], [40])
            self.assertEqual(chart["unique_views"], [20])

        status, _, body = self._request("GET", "/api/repo/sources?repo=my-repo")
        self.assertEqual(status, 200)
        sources = json.loads(body)
        self.assertEqual(sources["referrers"][0]["referrer"], "google.com")
        self.assertEqual(sources["popular_paths"][0]["path"], "/taylor/my-repo")

        # Both badge routes return valid SVG
        for badge_path in ("/badge/my-repo/total.svg", "/api/badge/my-repo"):
            status, headers, svg = self._request("GET", badge_path)
            self.assertEqual(status, 200)
            self.assertIn("image/svg+xml", headers.get("Content-Type", ""))
            self.assertIn(">15<", svg)

        # Export download & import round-trip
        status, headers, export_raw = self._request("GET", "/api/export?download=1")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        exported = json.loads(export_raw)

        status, _, import_raw = self._request(
            "POST",
            "/api/import",
            body=json.dumps({"import": exported, "replace_existing": False}).encode("utf-8"),
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(import_raw)["success"])

    def test_oauth_enabled_blocks_unauthenticated_api_access(self):
        os.environ["GITHUB_CLIENT_ID"] = "cid"
        os.environ["GITHUB_CLIENT_SECRET"] = "csec"
        status, _, body = self._request("GET", "/api/stats")
        self.assertEqual(status, 401)
        self.assertFalse(json.loads(body)["success"])


class TestCLIAndScheduler(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmpdir.name) / "cli.db")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_cli_repos_status_and_export_import(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["repos", "add", "demo-repo", "--org", "--db", self.db_path])
        self.assertEqual(rc, 0)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["status", "--json", "--db", self.db_path])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["repositories"][0]["repo"], "demo-repo")
        self.assertEqual(data["repositories"][0]["owner_type"], "org")

        export_file = str(Path(self.tmpdir.name) / "backup.json")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["export", "--db", self.db_path, "-o", export_file])
        self.assertEqual(rc, 0)
        self.assertTrue(Path(export_file).is_file())

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["repos", "remove", "demo-repo", "--db", self.db_path])
        self.assertEqual(rc, 0)

    def test_scheduler_plist_systemd_and_intervals(self):
        self.assertEqual(parse_sync_interval("daily"), 86400)
        self.assertEqual(parse_sync_interval("12h"), 43200)
        self.assertEqual(parse_sync_interval("30m"), 1800)
        self.assertEqual(parse_clock_time("09:15"), (9, 15))
        with self.assertRaises(ValueError):
            parse_clock_time("25:00")

        plist_dict = build_launchd_plist(
            db_path=self.db_path,
            at_times=["09:00", "21:00"],
            python_executable="/usr/bin/python3",
        )
        xml = render_launchd_plist_xml(plist_dict)
        parsed = plistlib.loads(xml.encode("utf-8"))
        self.assertEqual(parsed["Label"], "com.git-clone-stats.sync")
        self.assertEqual(
            parsed["StartCalendarInterval"],
            [{"Hour": 9, "Minute": 0}, {"Hour": 21, "Minute": 0}],
        )
        self.assertIn("--db", parsed["ProgramArguments"])

        interval_plist = build_launchd_plist(db_path=self.db_path, interval="6h")
        self.assertEqual(interval_plist["StartInterval"], 21600)
        self.assertNotIn("StartCalendarInterval", interval_plist)

        service, timer = build_systemd_units(db_path=self.db_path, at_times=["08:00"])
        self.assertIn("Persistent=true", timer)
        self.assertIn("08:00:00", timer)
        self.assertIn("git_clone_stats.cli sync", service)

        cron = build_cron_line(db_path=self.db_path, at_times=["09:00", "21:00"])
        self.assertTrue(cron.startswith("0 9,21 * * *"))

        # Dry-run CLI schedule install prints valid config without touching system
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["schedule", "install", "--dry-run", "--db", self.db_path])
        self.assertEqual(rc, 0)
        self.assertIn("git_clone_stats.cli", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
