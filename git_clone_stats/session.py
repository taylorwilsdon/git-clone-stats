#!/usr/bin/env python3
"""
Lightweight session management for multi-user support.

Provides encrypted cookie-based sessions and signed OAuth CSRF state tokens.
"""

import base64
import hashlib
import json
import logging
import os
import secrets
import time
from http.cookies import SimpleCookie
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Process-local fallback secret when SESSION_SECRET is unset (dev convenience).
_EPHEMERAL_SECRET: Optional[str] = None


def _get_fernet_cls() -> Any:
    try:
        from cryptography.fernet import Fernet

        return Fernet
    except ImportError as exc:
        raise ImportError(
            "cryptography is required for OAuth session management. "
            "Install it with: pip install 'git-clone-stats[oauth]'"
        ) from exc


class SessionManager:
    """Simple, secure session management using Fernet-encrypted cookies."""

    def __init__(self, secret_key: Optional[str] = None):
        global _EPHEMERAL_SECRET

        if secret_key is None:
            secret_key = os.environ.get("SESSION_SECRET")
            if not secret_key:
                if _EPHEMERAL_SECRET is None:
                    _EPHEMERAL_SECRET = base64.urlsafe_b64encode(os.urandom(32)).decode()
                    logger.warning(
                        "SESSION_SECRET not set; using an ephemeral secret for this process."
                    )
                secret_key = _EPHEMERAL_SECRET

        Fernet = _get_fernet_cls()
        try:
            key_bytes = secret_key.encode() if isinstance(secret_key, str) else secret_key
            try:
                self.cipher = Fernet(key_bytes)
            except Exception:
                key_hash = hashlib.sha256(key_bytes).digest()
                self.cipher = Fernet(base64.urlsafe_b64encode(key_hash))
        except Exception as e:
            raise ValueError(f"Invalid session secret key: {e}") from e

    def create_session(self, user_data: Dict[str, Any]) -> str:
        """Create an encrypted session cookie value."""
        now = int(time.time())
        session_data = {
            "user": user_data,
            "created_at": now,
            "expires_at": now + (7 * 24 * 60 * 60),
        }
        json_data = json.dumps(session_data).encode("utf-8")
        encrypted_data = self.cipher.encrypt(json_data)
        return base64.urlsafe_b64encode(encrypted_data).decode("ascii")

    def get_session(self, session_cookie: str) -> Optional[Dict[str, Any]]:
        """Decrypt and validate a session cookie."""
        try:
            encrypted_data = base64.urlsafe_b64decode(session_cookie.encode("ascii"))
            json_data = self.cipher.decrypt(encrypted_data)
            session_data = json.loads(json_data.decode("utf-8"))
            if session_data.get("expires_at", 0) < int(time.time()):
                return None
            return session_data.get("user")
        except Exception:
            return None

    def create_state_token(self, ttl_seconds: int = 600) -> str:
        """Create a stateless, encrypted, time-limited OAuth CSRF state token."""
        payload = {
            "nonce": secrets.token_urlsafe(16),
            "exp": int(time.time()) + ttl_seconds,
        }
        encrypted = self.cipher.encrypt(json.dumps(payload).encode("utf-8"))
        return base64.urlsafe_b64encode(encrypted).decode("ascii")

    def validate_state_token(self, state_token: Optional[str]) -> bool:
        """Verify an OAuth CSRF state token created by create_state_token()."""
        if not state_token:
            return False
        try:
            encrypted = base64.urlsafe_b64decode(state_token.encode("ascii"))
            payload = json.loads(self.cipher.decrypt(encrypted).decode("utf-8"))
            return bool(payload.get("nonce")) and int(payload.get("exp", 0)) >= int(time.time())
        except Exception:
            return False

    def create_cookie_header(
        self,
        session_value: str,
        domain: Optional[str] = None,
        secure: bool = True,
    ) -> str:
        """Create a Set-Cookie header for the session."""
        cookie: SimpleCookie = SimpleCookie()
        cookie["session"] = session_value
        cookie["session"]["httponly"] = True
        if secure:
            cookie["session"]["secure"] = True
        cookie["session"]["samesite"] = "Lax"
        cookie["session"]["max-age"] = 7 * 24 * 60 * 60
        cookie["session"]["path"] = "/"

        if domain:
            cookie["session"]["domain"] = domain

        return cookie["session"].OutputString()

    def create_logout_cookie_header(self, secure: bool = True) -> str:
        """Create a Set-Cookie header to clear the session cookie."""
        cookie: SimpleCookie = SimpleCookie()
        cookie["session"] = ""
        cookie["session"]["httponly"] = True
        if secure:
            cookie["session"]["secure"] = True
        cookie["session"]["samesite"] = "Lax"
        cookie["session"]["expires"] = "Thu, 01 Jan 1970 00:00:00 GMT"
        cookie["session"]["max-age"] = 0
        cookie["session"]["path"] = "/"

        return cookie["session"].OutputString()

    def extract_session_from_headers(self, headers_dict: Dict[str, str]) -> Optional[Dict[str, Any]]:
        """Extract session data from HTTP headers."""
        cookie_header = None
        for header_name, header_value in headers_dict.items():
            if header_name.lower() == "cookie":
                cookie_header = header_value
                break

        if not cookie_header:
            return None

        cookie: SimpleCookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None

        if "session" not in cookie:
            return None

        return self.get_session(cookie["session"].value)


def get_session_manager() -> SessionManager:
    """Get a configured session manager instance."""
    return SessionManager()
