#!/usr/bin/env python3
"""
GitHub OAuth authentication handlers.

Implements the GitHub OAuth 2.0 flow with stateless CSRF state verification.
"""

import logging
import os
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import requests

from .session import get_session_manager

logger = logging.getLogger(__name__)


class GitHubOAuth:
    """GitHub OAuth 2.0 authentication handler."""

    def __init__(self, client_id: Optional[str] = None, client_secret: Optional[str] = None):
        self.client_id = client_id or os.environ.get("GITHUB_CLIENT_ID")
        self.client_secret = client_secret or os.environ.get("GITHUB_CLIENT_SECRET")

        if not self.client_id or not self.client_secret:
            raise ValueError(
                "GitHub OAuth credentials not configured. "
                "Set GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET environment variables."
            )

        self.session_manager = get_session_manager()
        self.authorize_url = "https://github.com/login/oauth/authorize"
        self.token_url = "https://github.com/login/oauth/access_token"
        self.user_api_url = "https://api.github.com/user"

    def get_authorization_url(self, redirect_uri: str, state: Optional[str] = None) -> str:
        """Generate GitHub OAuth authorization URL with signed CSRF state token."""
        if state is None:
            state = self.session_manager.create_state_token()

        params = {
            "client_id": self.client_id,
            "redirect_uri": redirect_uri,
            "scope": "repo",
            "state": state,
        }
        return f"{self.authorize_url}?{urlencode(params)}"

    def validate_state(self, state: Optional[str]) -> bool:
        """Validate the OAuth state parameter returned by GitHub."""
        return self.session_manager.validate_state_token(state)

    def exchange_code_for_token(self, code: str, redirect_uri: str) -> Optional[str]:
        """Exchange authorization code for access token."""
        try:
            data = {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "code": code,
                "redirect_uri": redirect_uri,
            }
            headers = {
                "Accept": "application/json",
                "User-Agent": "git-clone-stats",
            }
            response = requests.post(self.token_url, data=data, headers=headers, timeout=30)
            response.raise_for_status()
            token_data = response.json()

            if "access_token" in token_data:
                return token_data["access_token"]

            error = token_data.get("error_description") or token_data.get("error") or "Unknown error"
            logger.error("Token exchange failed: %s", error)
            return None
        except Exception as e:
            logger.error("Error exchanging code for token: %s", e)
            return None

    def get_user_info(self, access_token: str) -> Optional[Dict[str, Any]]:
        """Get user information from GitHub API."""
        try:
            headers = {
                "Authorization": f"token {access_token}",
                "Accept": "application/json",
                "User-Agent": "git-clone-stats",
            }
            response = requests.get(self.user_api_url, headers=headers, timeout=30)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error("Error getting user info: %s", e)
            return None

    def create_user_session(self, user_data: Dict[str, Any]) -> str:
        """Create an encrypted session cookie storing the internal DB user_id."""
        session_data = {
            "user_id": user_data.get("user_id", user_data["id"]),
            "github_id": user_data["id"],
            "github_username": user_data["login"],
            "github_name": user_data.get("name"),
            "github_email": user_data.get("email"),
            "github_avatar_url": user_data.get("avatar_url"),
        }
        return self.session_manager.create_session(session_data)

    def validate_session(self, request_headers: Dict[str, str]) -> Optional[Dict[str, Any]]:
        """Validate user session from request headers."""
        return self.session_manager.extract_session_from_headers(request_headers)

    def create_logout_response(self, secure: bool = True) -> str:
        """Create Set-Cookie header to clear the session."""
        return self.session_manager.create_logout_cookie_header(secure=secure)


class AuthenticationRequired(Exception):
    """Exception raised when authentication is required but not provided."""


def get_oauth_handler() -> GitHubOAuth:
    """Get a configured GitHub OAuth handler."""
    return GitHubOAuth()


def require_authentication(request_headers: Dict[str, str]) -> Dict[str, Any]:
    """Require authentication for endpoints."""
    oauth = get_oauth_handler()
    user_session = oauth.validate_session(request_headers)
    if not user_session:
        raise AuthenticationRequired("Authentication required")
    return user_session


def is_oauth_configured() -> bool:
    """Check if GitHub OAuth is properly configured."""
    return bool(os.environ.get("GITHUB_CLIENT_ID") and os.environ.get("GITHUB_CLIENT_SECRET"))
