#!/usr/bin/env python3
"""
GitHub Repository Clone Statistics Web Server

Exposes collected clone, view, referrer, and popular path statistics via a
threaded HTTP server with JSON API, SVG badges, and static web dashboard.
"""

import html
import http.server
import json
import logging
import os
import re
import threading
import time
import urllib.parse
from http import HTTPStatus
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .app import run_sync
from .auth import get_oauth_handler, is_oauth_configured
from .config import load_env, parse_sync_interval, resolve_database_path
from .db_factory import get_database_manager
from .server_db_adapter import get_database_adapter
from .user_context import UserContext, UserContextManager

logger = logging.getLogger(__name__)


class ThreadingStatsServer(http.server.ThreadingHTTPServer):
    """Multi-threaded HTTP server with fast port reuse and db_path attachment."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        handler_class: Any,
        db_path: Optional[str] = None,
    ):
        self.db_path = db_path
        super().__init__(server_address, handler_class)


class StatsRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Custom HTTP request handler serving dashboard assets and JSON APIs."""

    def __init__(self, *args: Any, **kwargs: Any):
        static_dir = Path(__file__).parent / "static"
        super().__init__(*args, directory=str(static_dir), **kwargs)

    def _get_db_manager(self) -> Any:
        db_path = getattr(self.server, "db_path", None)
        return get_database_manager(db_path=db_path)

    def _is_https_request(self) -> bool:
        forwarded = self.headers.get("X-Forwarded-Proto", "").lower()
        if forwarded == "https":
            return True
        referer = self.headers.get("Referer", "").lower()
        if referer.startswith("https://"):
            return True
        host = self.headers.get("Host", "").lower()
        if host and not host.startswith(("localhost", "127.0.0.1", "[::1]")):
            return os.environ.get("FORCE_INSECURE_COOKIES", "").lower() != "true"
        return False

    def _build_redirect_uri(self) -> str:
        host = self.headers.get("Host", "localhost:8080")
        protocol = "https" if self._is_https_request() else "http"
        return f"{protocol}://{host}/auth/callback"

    def _send_json_response(
        self,
        data: Any,
        status: HTTPStatus = HTTPStatus.OK,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        payload = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        if extra_headers:
            for key, val in extra_headers.items():
                self.send_header(key, val)
        self.end_headers()
        self.wfile.write(payload)

    def _send_json_error(
        self, message: str, status: HTTPStatus = HTTPStatus.INTERNAL_SERVER_ERROR
    ) -> None:
        self._send_json_response({"success": False, "message": message}, status)

    def _require_user_context(self, db_manager: Any) -> Optional[UserContext]:
        headers = dict(self.headers)
        user_context = UserContextManager.from_request_headers(db_manager, headers)
        if is_oauth_configured() and not user_context.is_authenticated():
            self._send_json_error("Authentication required", HTTPStatus.UNAUTHORIZED)
            return None
        return user_context

    def _generate_badge_svg(self, label: str, message: str, color: str) -> str:
        """Generate an XML-escaped SVG badge."""
        safe_label = html.escape(label)
        safe_message = html.escape(message)
        safe_color = html.escape(color)

        label_width = len(label) * 7 + 10
        message_width = len(message) * 7 + 10
        total_width = label_width + message_width

        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_width}" height="20">'
            '<linearGradient id="b" x2="0" y2="100%">'
            '<stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
            '<stop offset="1" stop-opacity=".1"/>'
            "</linearGradient>"
            '<mask id="a">'
            f'<rect width="{total_width}" height="20" rx="3" fill="#fff"/>'
            "</mask>"
            '<g mask="url(#a)">'
            f'<rect width="{label_width}" height="20" fill="#555"/>'
            f'<rect x="{label_width}" width="{message_width}" height="20" fill="{safe_color}"/>'
            f'<rect width="{total_width}" height="20" fill="url(#b)"/>'
            "</g>"
            '<g fill="#fff" text-anchor="middle" '
            'font-family="DejaVu Sans,Verdana,Geneva,sans-serif" font-size="11">'
            f'<text x="{label_width / 2}" y="15" fill="#010101" fill-opacity=".3">{safe_label}</text>'
            f'<text x="{label_width / 2}" y="14">{safe_label}</text>'
            f'<text x="{label_width + message_width / 2}" y="15" fill="#010101" fill-opacity=".3">{safe_message}</text>'
            f'<text x="{label_width + message_width / 2}" y="14">{safe_message}</text>'
            "</g>"
            "</svg>"
        )

    def send_favicon(self) -> None:
        candidates = (
            Path(__file__).parent / "static" / "favicon.svg",
            Path(__file__).parent.parent / "favicon.svg",
        )
        favicon_path = next((p for p in candidates if p.exists()), None)
        try:
            if favicon_path is not None:
                svg_bytes = favicon_path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Content-Length", str(len(svg_bytes)))
                self.end_headers()
                self.wfile.write(svg_bytes)
            else:
                self.send_error(HTTPStatus.NOT_FOUND, "Favicon not found")
        except Exception as e:
            logger.error("Error serving favicon: %s", e)
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR, "Error serving favicon")

    def do_GET(self) -> None:
        parsed_path = urllib.parse.urlparse(self.path)
        path = parsed_path.path
        query_params = urllib.parse.parse_qs(parsed_path.query)

        if path == "/health":
            self._send_json_response({"status": "ok"})
            return

        # OAuth endpoints
        if path == "/auth/login":
            self.handle_oauth_login()
        elif path == "/auth/callback":
            self.handle_oauth_callback(query_params)
        elif path == "/auth/logout":
            self.handle_oauth_logout()
        elif path == "/auth/status":
            self.handle_auth_status()
        # API endpoints
        elif path == "/api/stats":
            self.send_stats()
        elif path in ("/api/chart-data", "/chart-data"):
            try:
                days = int(query_params.get("days", [30])[0])
            except ValueError:
                self._send_json_error("Invalid 'days' parameter", HTTPStatus.BAD_REQUEST)
                return
            repo_filter = query_params.get("repo", [None])[0] or None
            self.send_chart_data(days=days, repo=repo_filter)
        elif path == "/api/sync":
            self.send_sync_response()
        elif path == "/api/tracked-repos":
            self.send_tracked_repos()
        elif path == "/api/repo/history":
            repo_name = query_params.get("repo", [None])[0]
            history_type = query_params.get("type", ["clones"])[0]
            try:
                days = int(query_params.get("days", [30])[0])
            except ValueError:
                self._send_json_error("Invalid 'days' parameter", HTTPStatus.BAD_REQUEST)
                return
            if repo_name:
                self.send_repo_history(repo_name, history_type, days)
            else:
                self._send_json_error("Missing 'repo' parameter", HTTPStatus.BAD_REQUEST)
        elif path == "/api/repo/sources":
            repo_name = query_params.get("repo", [None])[0]
            if repo_name:
                self.send_repo_sources(repo_name)
            else:
                self._send_json_error("Missing 'repo' parameter", HTTPStatus.BAD_REQUEST)
        elif path in ("/api/export", "/export"):
            download = path == "/export" or query_params.get("download", ["0"])[0] in ("1", "true")
            self.send_database_export(as_download=download)
        elif match := re.match(r"^/badge/(.+)/total\.svg$", path):
            repo_name = urllib.parse.unquote(match.group(1))
            self.send_badge(repo_name)
        elif match := re.match(r"^/api/badge/(.+)$", path):
            repo_name = urllib.parse.unquote(match.group(1))
            self.send_badge(repo_name)
        elif path in ("/", "/index.html"):
            self.path = "/index.html"
            super().do_GET()
        elif path == "/favicon.ico":
            self.send_favicon()
        elif path.startswith("/static/"):
            self.path = "/" + path[len("/static/"):]
            super().do_GET()
        else:
            super().do_GET()

    def do_POST(self) -> None:
        parsed_path = urllib.parse.urlparse(self.path)
        path = parsed_path.path

        if path == "/api/tracked-repos/add":
            self.add_tracked_repo()
        elif path == "/api/tracked-repos/remove":
            self.remove_tracked_repo()
        elif path in ("/api/import", "/import"):
            self.import_database()
        elif path == "/api/sync":
            self.send_sync_response()
        else:
            self.send_error(HTTPStatus.NOT_FOUND, "Endpoint not found")

    def _read_json_body(self, max_bytes: int = 10 * 1024 * 1024) -> Optional[Dict[str, Any]]:
        content_length_raw = self.headers.get("Content-Length")
        if not content_length_raw:
            self._send_json_error("Missing Content-Length header", HTTPStatus.BAD_REQUEST)
            return None
        try:
            content_length = int(content_length_raw)
        except ValueError:
            self._send_json_error("Invalid Content-Length header", HTTPStatus.BAD_REQUEST)
            return None
        if content_length > max_bytes:
            self._send_json_error("Request body too large", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return None
        raw = self.rfile.read(content_length)
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            self._send_json_error("Invalid JSON in request body", HTTPStatus.BAD_REQUEST)
            return None

    def send_sync_response(self) -> None:
        logger.info("Sync requested from web UI.")
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = UserContextManager.from_request_headers(
                    db_manager, dict(self.headers)
                )
                if not user_context.is_authenticated():
                    self._send_json_error("Authentication required", HTTPStatus.UNAUTHORIZED)
                    return

                success, message = user_context.sync_repositories()
                status = HTTPStatus.OK if success else HTTPStatus.INTERNAL_SERVER_ERROR
                self._send_json_response({"success": success, "message": message}, status)
        except Exception as e:
            logger.error("Sync error: %s", e)
            self._send_json_error("Sync failed", HTTPStatus.INTERNAL_SERVER_ERROR)

    def get_stats_for_repo(
        self, repo_name: str, user_id: Optional[int] = None
    ) -> Optional[Dict[str, Any]]:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                adapter = get_database_adapter(db_manager)
                stats = adapter.get_stats_for_repo(repo_name, user_id=user_id)
                return {
                    "total_clones": stats.get("total_clones", 0),
                    "total_unique_clones": stats.get("total_unique_clones", 0),
                    "total_views": stats.get("total_views", 0),
                    "total_unique_views": stats.get("total_unique_views", 0),
                }
        except Exception as e:
            logger.error("Database error for repo %s: %s", repo_name, e)
            return None

    def send_badge(self, repo_name: str) -> None:
        stats = self.get_stats_for_repo(repo_name)
        if stats is None:
            self.send_error(
                HTTPStatus.INTERNAL_SERVER_ERROR, "Failed to retrieve stats from the database."
            )
            return

        total_clones = stats.get("total_clones", 0)
        svg_bytes = self._generate_badge_svg("clones", f"{total_clones:,}", "#007ec6").encode("utf-8")

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("Content-Length", str(len(svg_bytes)))
        self.end_headers()
        self.wfile.write(svg_bytes)

    def send_stats(self) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = self._require_user_context(db_manager)
                if user_context is None:
                    return
                adapter = get_database_adapter(db_manager)
                results = adapter.get_all_repos_summary(user_id=user_context.user_id)

                payload = {
                    "success": True,
                    "stats": results,
                    "github_username": user_context.github_username
                    or os.environ.get("GITHUB_USERNAME", ""),
                    "github_org": os.environ.get("GITHUB_ORG", ""),
                    "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                self._send_json_response(payload)
        except Exception as e:
            logger.error("Failed to retrieve stats: %s", e)
            self._send_json_error(f"Database error: {e}")

    def send_chart_data(self, days: int = 30, repo: Optional[str] = None) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = self._require_user_context(db_manager)
                if user_context is None:
                    return
                adapter = get_database_adapter(db_manager)
                chart_data = adapter.get_chart_data(
                    days=days, repo=repo, user_id=user_context.user_id
                )
            self._send_json_response(
                {
                    "success": True,
                    "chart_data": chart_data,
                    "days_requested": days,
                    "repo_filter": repo,
                }
            )
        except Exception as e:
            logger.error("Failed to retrieve chart data: %s", e)
            self._send_json_error(f"Database error: {e}")

    def send_repo_sources(self, repo_name: str) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = self._require_user_context(db_manager)
                if user_context is None:
                    return
                adapter = get_database_adapter(db_manager)
                sources = adapter.get_repo_traffic_sources(
                    repo_name, user_id=user_context.user_id
                )
            self._send_json_response({"success": True, **sources})
        except Exception as e:
            logger.error("Failed to retrieve traffic sources for %s: %s", repo_name, e)
            self._send_json_error(f"Database error: {e}")

    def send_tracked_repos(self) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = UserContextManager.from_request_headers(
                    db_manager, dict(self.headers)
                )
                if not user_context.is_authenticated():
                    self._send_json_error("Authentication required", HTTPStatus.UNAUTHORIZED)
                    return
                tracked_repos = user_context.get_tracked_repos()

            self._send_json_response({"success": True, "repositories": tracked_repos})
        except Exception as e:
            logger.error("Failed to retrieve tracked repos: %s", e)
            self._send_json_error(f"Database error: {e}")

    def add_tracked_repo(self) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = UserContextManager.from_request_headers(
                    db_manager, dict(self.headers)
                )
                if not user_context.is_authenticated():
                    self._send_json_error("Authentication required", HTTPStatus.UNAUTHORIZED)
                    return

                data = self._read_json_body()
                if data is None:
                    return

                repo_name = (data.get("repo_name") or "").strip()
                owner_type = data.get("owner_type", "user")

                if not repo_name:
                    self._send_json_error(
                        "Missing 'repo_name' in request body", HTTPStatus.BAD_REQUEST
                    )
                    return
                if owner_type not in ("user", "org"):
                    self._send_json_error(
                        "Invalid 'owner_type'. Must be 'user' or 'org'", HTTPStatus.BAD_REQUEST
                    )
                    return

                success = user_context.add_tracked_repo(repo_name, owner_type)
                if success:
                    self._send_json_response(
                        {"success": True, "message": f"Added {repo_name} to tracked repositories"}
                    )
                else:
                    self._send_json_error(f"Failed to add {repo_name} to tracked repositories")
        except Exception as e:
            logger.error("Failed to add tracked repo: %s", e)
            self._send_json_error(f"Server error: {e}")

    def remove_tracked_repo(self) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = UserContextManager.from_request_headers(
                    db_manager, dict(self.headers)
                )
                if not user_context.is_authenticated():
                    self._send_json_error("Authentication required", HTTPStatus.UNAUTHORIZED)
                    return

                data = self._read_json_body()
                if data is None:
                    return

                repo_name = (data.get("repo_name") or "").strip()
                if not repo_name:
                    self._send_json_error(
                        "Missing 'repo_name' in request body", HTTPStatus.BAD_REQUEST
                    )
                    return

                success = user_context.remove_tracked_repo(repo_name)
                if success:
                    self._send_json_response(
                        {
                            "success": True,
                            "message": f"Removed {repo_name} from tracked repositories",
                        }
                    )
                else:
                    self._send_json_error(
                        f"Failed to remove {repo_name} from tracked repositories"
                    )
        except Exception as e:
            logger.error("Failed to remove tracked repo: %s", e)
            self._send_json_error(f"Server error: {e}")

    def send_repo_history(
        self, repo_name: str, history_type: str = "clones", days: int = 30
    ) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = self._require_user_context(db_manager)
                if user_context is None:
                    return
                adapter = get_database_adapter(db_manager)
                history_data = adapter.get_repo_history(
                    repo_name, history_type, days, user_id=user_context.user_id
                )

            self._send_json_response(
                {
                    "success": True,
                    "repo": repo_name,
                    "type": history_type,
                    "days": days,
                    "data": history_data,
                }
            )
        except Exception as e:
            logger.error("Failed to retrieve history for %s: %s", repo_name, e)
            self._send_json_error(f"Database error: {e}")

    def send_database_export(self, as_download: bool = False) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = self._require_user_context(db_manager)
                if user_context is None:
                    return
                export_data = db_manager.export_database(user_id=user_context.user_id)

            if as_download:
                filename = f"github_stats_backup_{time.strftime('%Y-%m-%d')}.json"
                self._send_json_response(
                    export_data,
                    extra_headers={
                        "Content-Disposition": f'attachment; filename="{filename}"'
                    },
                )
            else:
                self._send_json_response(
                    {
                        "success": True,
                        "export": export_data,
                        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                )
        except Exception as e:
            logger.error("Failed to export database: %s", e)
            self._send_json_error(f"Export error: {e}")

    def import_database(self) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = self._require_user_context(db_manager)
                if user_context is None:
                    return

                data = self._read_json_body()
                if data is None:
                    return

                # Support both {"import": {...}, "replace_existing": ...} and direct export payload
                if "import" in data and isinstance(data["import"], dict):
                    import_data = data["import"]
                    replace_existing = bool(data.get("replace_existing", False))
                elif any(k in data for k in ("clone_history", "view_history", "tracked_repos")):
                    import_data = data
                    replace_existing = bool(data.get("replace_existing", False))
                else:
                    self._send_json_error(
                        "Missing 'import' data in request body", HTTPStatus.BAD_REQUEST
                    )
                    return

                success = db_manager.import_database(
                    import_data,
                    replace_existing=replace_existing,
                    user_id=user_context.user_id,
                )

            if success:
                self._send_json_response(
                    {"success": True, "message": "Database imported successfully"}
                )
            else:
                self._send_json_error("Failed to import database")
        except Exception as e:
            logger.error("Failed to import database: %s", e)
            self._send_json_error(f"Import error: {e}")

    # --- OAuth authentication endpoints ---

    def handle_oauth_login(self) -> None:
        if not is_oauth_configured():
            self._send_json_error("OAuth not configured", HTTPStatus.SERVICE_UNAVAILABLE)
            return

        try:
            oauth = get_oauth_handler()
            redirect_uri = self._build_redirect_uri()
            auth_url = oauth.get_authorization_url(redirect_uri)

            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", auth_url)
            self.end_headers()
        except Exception as e:
            logger.error("OAuth login error: %s", e)
            self._send_json_error("OAuth login failed", HTTPStatus.INTERNAL_SERVER_ERROR)

    def handle_oauth_callback(self, query_params: Dict[str, Any]) -> None:
        if not is_oauth_configured():
            self._send_json_error("OAuth not configured", HTTPStatus.SERVICE_UNAVAILABLE)
            return

        try:
            code = query_params.get("code", [None])[0]
            state = query_params.get("state", [None])[0]
            if not code:
                error = query_params.get("error", ["unknown"])[0]
                self._send_json_error(
                    f"OAuth authorization failed: {error}", HTTPStatus.BAD_REQUEST
                )
                return

            oauth = get_oauth_handler()
            if not oauth.validate_state(state):
                self._send_json_error("Invalid or expired OAuth state", HTTPStatus.BAD_REQUEST)
                return

            redirect_uri = self._build_redirect_uri()
            access_token = oauth.exchange_code_for_token(code, redirect_uri)
            if not access_token:
                self._send_json_error(
                    "Failed to exchange code for token", HTTPStatus.INTERNAL_SERVER_ERROR
                )
                return

            user_info = oauth.get_user_info(access_token)
            if not user_info:
                self._send_json_error(
                    "Failed to get user information", HTTPStatus.INTERNAL_SERVER_ERROR
                )
                return

            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_id = db_manager.create_or_update_user(user_info, access_token)
                user_info["user_id"] = user_id

            session_cookie = oauth.create_user_session(user_info)
            cookie_header = oauth.session_manager.create_cookie_header(
                session_cookie, secure=self._is_https_request()
            )

            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", cookie_header)
            self.end_headers()
        except Exception as e:
            logger.error("OAuth callback error: %s", e)
            self._send_json_error("OAuth callback failed", HTTPStatus.INTERNAL_SERVER_ERROR)

    def handle_oauth_logout(self) -> None:
        try:
            oauth = get_oauth_handler()
            logout_cookie = oauth.create_logout_response(secure=self._is_https_request())

            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", logout_cookie)
            self.end_headers()
        except Exception as e:
            logger.error("Logout error: %s", e)
            self._send_json_error("Logout failed", HTTPStatus.INTERNAL_SERVER_ERROR)

    def handle_auth_status(self) -> None:
        try:
            db_manager = self._get_db_manager()
            with db_manager:
                db_manager.setup_database()
                user_context = UserContextManager.from_request_headers(
                    db_manager, dict(self.headers)
                )
                self._send_json_response(
                    {
                        "authenticated": user_context.is_authenticated(),
                        "oauth_configured": is_oauth_configured(),
                        "user": user_context.get_user_info()
                        if user_context.is_authenticated()
                        else None,
                    }
                )
        except Exception as e:
            logger.error("Auth status error: %s", e)
            self._send_json_error("Failed to check auth status", HTTPStatus.INTERNAL_SERVER_ERROR)


class BackgroundSyncThread(threading.Thread):
    """A background thread to periodically sync stats while the server runs."""

    def __init__(self, interval: int = 86400, db_path: Optional[str] = None):
        super().__init__(daemon=True)
        self.interval = interval
        self.db_path = db_path
        self._stop_event = threading.Event()

    def run(self) -> None:
        logger.info("Starting background sync thread (interval: %ds)", self.interval)
        while not self._stop_event.wait(self.interval):
            try:
                logger.info("Running scheduled server sync...")
                success, message = run_sync(db_path=self.db_path, quiet=True)
                if success:
                    logger.info("Scheduled sync completed: %s", message)
                else:
                    logger.error("Scheduled sync failed: %s", message)
            except Exception as e:
                logger.error("Error in background sync: %s", e)

    def stop(self) -> None:
        self._stop_event.set()


def run_server(
    port: int = 8080,
    enable_background_sync: bool = True,
    sync_interval: Optional[int] = None,
    db_path: Optional[str] = None,
    env_file: Optional[str] = None,
) -> None:
    """Run the statistics web server."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )
    load_env(env_file=env_file)

    resolved_db = resolve_database_path(db_path)
    resolved_interval = (
        sync_interval
        if sync_interval is not None
        else parse_sync_interval(os.environ.get("SYNC_INTERVAL"))
    )

    logger.info("Initializing database at: %s", resolved_db)
    db_manager = get_database_manager(db_path=resolved_db)
    if hasattr(db_manager, "setup_database"):
        with db_manager as db:
            db.setup_database()
            logger.info("Database tables initialized successfully")

    sync_thread: Optional[BackgroundSyncThread] = None
    if enable_background_sync:
        sync_thread = BackgroundSyncThread(interval=resolved_interval, db_path=resolved_db)
        sync_thread.start()

    with ThreadingStatsServer(("", port), StatsRequestHandler, db_path=resolved_db) as httpd:
        logger.info("Starting server on http://localhost:%d", port)
        if enable_background_sync:
            logger.info("In-process background sync enabled (interval: %ds)", resolved_interval)
        else:
            logger.info("In-process background sync disabled")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            logger.info("Server stopped by user")
            if sync_thread:
                sync_thread.stop()


if __name__ == "__main__":
    run_server(port=int(os.environ.get("PORT", 8080)))
