#!/usr/bin/env python3
"""
User context management for multi-user OAuth and legacy single-user support.
"""

import os
from typing import Any, Dict, List, Optional, Tuple

from .app import GitHubStatsTracker
from .auth import is_oauth_configured
from .config import resolve_github_token, resolve_github_username


class UserContext:
    """Manages user context for both OAuth and legacy authentication modes."""

    def __init__(self, db_manager: Any, user_session: Optional[Dict[str, Any]] = None):
        self.db_manager = db_manager
        self.user_session = user_session
        self.is_oauth_mode = is_oauth_configured()

        if self.is_oauth_mode and user_session:
            self.user_id: Optional[int] = user_session.get("user_id")
            self.github_username: Optional[str] = user_session.get("github_username")
            self.github_token: Optional[str] = self._get_user_token()
        elif self.is_oauth_mode:
            self.user_id = None
            self.github_username = None
            self.github_token = None
        else:
            self.user_id = None
            self.github_username, _ = resolve_github_username()
            self.github_token, _ = resolve_github_token()

    def _get_user_token(self) -> Optional[str]:
        """Get GitHub token for the current OAuth user."""
        if not self.user_id or not hasattr(self.db_manager, "get_user_by_id"):
            return None
        user_data = self.db_manager.get_user_by_id(self.user_id)
        if not user_data and self.user_session and self.user_session.get("github_id"):
            # Backward compatibility for cookies created before user_id fix
            user_data = self.db_manager.get_user_by_github_id(self.user_session["github_id"])
            if user_data:
                self.user_id = user_data["id"]
        return user_data.get("github_token") if user_data else None

    def is_authenticated(self) -> bool:
        """Check if user is properly authenticated."""
        if self.is_oauth_mode:
            return bool(self.user_session and self.user_id and self.github_token)
        return bool(self.github_username and self.github_token)

    def get_user_info(self) -> Dict[str, Any]:
        """Get user information for display."""
        if self.is_oauth_mode and self.user_session:
            return {
                "username": self.user_session.get("github_username"),
                "name": self.user_session.get("github_name"),
                "email": self.user_session.get("github_email"),
                "avatar_url": self.user_session.get("github_avatar_url"),
                "auth_mode": "oauth",
            }
        return {
            "username": self.github_username,
            "name": None,
            "email": None,
            "avatar_url": None,
            "auth_mode": "legacy",
        }

    def get_tracked_repos(self) -> List[Dict[str, Any]]:
        """Get tracked repositories for the current user context."""
        try:
            return self.db_manager.get_tracked_repos(user_id=self.user_id)
        except TypeError:
            return self.db_manager.get_tracked_repos()

    def add_tracked_repo(self, repo_name: str, owner_type: str = "user") -> bool:
        """Add a repository to tracking for the current user context."""
        try:
            return self.db_manager.add_tracked_repo(repo_name, owner_type, user_id=self.user_id)
        except TypeError:
            return self.db_manager.add_tracked_repo(repo_name, owner_type)

    def remove_tracked_repo(self, repo_name: str) -> bool:
        """Remove a repository from tracking for the current user context."""
        try:
            return self.db_manager.remove_tracked_repo(repo_name, user_id=self.user_id)
        except TypeError:
            return self.db_manager.remove_tracked_repo(repo_name)

    def create_stats_tracker(self) -> GitHubStatsTracker:
        """Create a GitHubStatsTracker scoped to the current user context."""
        if not self.is_authenticated():
            raise ValueError("User not authenticated")

        tracked_repos = self.get_tracked_repos()
        repo_names = [repo["repo_name"] for repo in tracked_repos]
        return GitHubStatsTracker(
            github_token=self.github_token or "",
            github_username=self.github_username or "",
            repos=repo_names,
            db_manager=self.db_manager,
            user_id=self.user_id,
        )

    def sync_repositories(self) -> Tuple[bool, str]:
        """Sync repositories for the current user context."""
        try:
            if not self.is_authenticated():
                return False, "User not authenticated"

            tracker = self.create_stats_tracker()
            results = tracker.update_all_repositories()
            failures = [r for r in results if not r.success]
            if failures:
                failed = ", ".join(r.repo for r in failures)
                return False, f"Sync finished with {len(failures)} error(s): {failed}"
            return True, f"Synced {len(results)} repository(ies) successfully"
        except Exception as e:
            return False, f"Sync failed: {e}"


class UserContextManager:
    """Factory for creating user contexts."""

    @staticmethod
    def from_request_headers(db_manager: Any, headers: Dict[str, str]) -> UserContext:
        if is_oauth_configured():
            from .auth import get_oauth_handler

            oauth = get_oauth_handler()
            user_session = oauth.validate_session(headers)
            return UserContext(db_manager, user_session)
        return UserContext(db_manager, None)

    @staticmethod
    def for_legacy_mode(db_manager: Any) -> UserContext:
        return UserContext(db_manager, None)

    @staticmethod
    def for_oauth_user(db_manager: Any, user_session: Dict[str, Any]) -> UserContext:
        return UserContext(db_manager, user_session)


def requires_auth(func: Any) -> Any:
    """Decorator to require authentication for user context operations."""

    def wrapper(self: UserContext, *args: Any, **kwargs: Any) -> Any:
        if not self.is_authenticated():
            if self.is_oauth_mode:
                raise ValueError("OAuth authentication required")
            raise ValueError(
                "GitHub credentials not configured. "
                "Set GITHUB_TOKEN and GITHUB_USERNAME environment variables."
            )
        return func(self, *args, **kwargs)

    return wrapper
