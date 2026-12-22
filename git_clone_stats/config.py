#!/usr/bin/env python3
"""
Configuration, environment loading, and path helpers for git-clone-stats.
"""

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_SYNC_INTERVAL_SECONDS = 86400  # daily

_INTERVAL_PRESETS = {
    "hourly": 3600,
    "daily": 86400,
    "weekly": 7 * 86400,
    "biweekly": 14 * 86400,
}


def default_config_dir() -> Path:
    """Return the XDG-style configuration directory for git-clone-stats."""
    xdg_config = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg_config) if xdg_config else Path.home() / ".config"
    return base / "git-clone-stats"


def default_state_dir() -> Path:
    """Return the XDG-style state/log directory for git-clone-stats."""
    xdg_state = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg_state) if xdg_state else Path.home() / ".local" / "state"
    return base / "git-clone-stats"


def _parse_env_file_fallback(path: Path) -> None:
    """Minimal .env loader when python-dotenv is not installed."""
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def find_env_file(explicit_path: Optional[str] = None) -> Optional[Path]:
    """Locate the first existing .env file in priority order."""
    candidates = []
    if explicit_path:
        candidates.append(Path(explicit_path).expanduser())
    env_override = os.environ.get("GIT_CLONE_STATS_ENV_FILE")
    if env_override:
        candidates.append(Path(env_override).expanduser())
    candidates.append(Path.cwd() / ".env")
    candidates.append(default_config_dir() / ".env")

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def load_env(env_file: Optional[str] = None, override: bool = False) -> Optional[Path]:
    """Load environment variables from .env without clobbering explicit env vars."""
    target = find_env_file(env_file)
    if target is None:
        if env_file:
            logger.warning("Specified env file not found: %s", env_file)
        return None

    try:
        from dotenv import load_dotenv

        load_dotenv(dotenv_path=target, override=override)
    except ImportError:
        _parse_env_file_fallback(target)

    logger.debug("Loaded environment from %s", target)
    return target


def resolve_database_path(db_path: Optional[str] = None) -> str:
    """Resolve the SQLite database path from CLI arg, env var, or default."""
    raw = db_path or os.environ.get("DATABASE_PATH") or "github_stats.db"
    return str(Path(raw).expanduser())


def parse_sync_interval(value: Optional[str]) -> int:
    """Parse SYNC_INTERVAL strings like 'daily', '12h', '30m', '7d', or seconds."""
    if not value:
        return DEFAULT_SYNC_INTERVAL_SECONDS

    normalized = str(value).strip().lower()
    if normalized in _INTERVAL_PRESETS:
        return _INTERVAL_PRESETS[normalized]

    if normalized.isdigit():
        seconds = int(normalized)
        return max(60, seconds)

    match = re.fullmatch(r"(\d+)\s*([smhd])", normalized)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        multipliers = {"s": 1, "m": 60, "h": 3600, "d": 86400}
        return max(60, amount * multipliers[unit])

    logger.warning(
        "Unrecognized SYNC_INTERVAL '%s'; falling back to daily (%ds)",
        value,
        DEFAULT_SYNC_INTERVAL_SECONDS,
    )
    return DEFAULT_SYNC_INTERVAL_SECONDS


_GH_TOKEN_SENTINELS = {"gh", "gh-cli", "keyring", "auto"}


def find_gh_binary() -> Optional[str]:
    """Locate the GitHub CLI (`gh`) binary, including common macOS launchd paths."""
    found = shutil.which("gh")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/gh", "/usr/local/bin/gh", "/usr/bin/gh"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _gh_clean_env() -> dict:
    """Return process env without GITHUB_TOKEN/GH_TOKEN so `gh` reads its keyring."""
    env = os.environ.copy()
    env.pop("GITHUB_TOKEN", None)
    env.pop("GH_TOKEN", None)
    return env


def get_gh_cli_token() -> Optional[str]:
    """Retrieve the active GitHub OAuth token stored by `gh auth login`."""
    gh_bin = find_gh_binary()
    if not gh_bin:
        return None
    try:
        proc = subprocess.run(
            [gh_bin, "auth", "token"],
            capture_output=True,
            text=True,
            timeout=10,
            env=_gh_clean_env(),
            check=False,
        )
        token = proc.stdout.strip()
        if proc.returncode == 0 and token and token.lower() not in _GH_TOKEN_SENTINELS:
            return token
    except Exception as exc:
        logger.debug("Could not retrieve token from gh CLI: %s", exc)
    return None


def get_gh_cli_username() -> Optional[str]:
    """Retrieve the logged-in GitHub username from `gh` CLI."""
    gh_bin = find_gh_binary()
    if not gh_bin:
        return None
    try:
        proc = subprocess.run(
            [gh_bin, "auth", "status"],
            capture_output=True,
            text=True,
            timeout=10,
            env=_gh_clean_env(),
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        match = re.search(r"Logged in to github\.com account\s+([A-Za-z0-9-]+)", combined)
        if match:
            return match.group(1)
    except Exception as exc:
        logger.debug("Could not retrieve username from gh CLI: %s", exc)
    return None


def resolve_github_token() -> Tuple[Optional[str], str]:
    """Resolve GitHub token from GITHUB_TOKEN env var or `gh` CLI OAuth keyring.

    Returns (token, source) where source is 'env', 'gh-cli', or 'none'.
    """
    raw = (os.environ.get("GITHUB_TOKEN") or "").strip()
    if raw and raw.lower() not in _GH_TOKEN_SENTINELS:
        return raw, "env"

    gh_token = get_gh_cli_token()
    if gh_token:
        return gh_token, "gh-cli"

    return None, "none"


def resolve_github_username() -> Tuple[Optional[str], str]:
    """Resolve GitHub username from GITHUB_USERNAME env var or `gh` CLI.

    Returns (username, source) where source is 'env', 'gh-cli', or 'none'.
    """
    raw = (os.environ.get("GITHUB_USERNAME") or "").strip()
    if raw:
        return raw, "env"

    gh_user = get_gh_cli_username()
    if gh_user:
        return gh_user, "gh-cli"

    return None, "none"

