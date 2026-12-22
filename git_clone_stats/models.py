#!/usr/bin/env python3
"""
Data models for GitHub repository statistics.

Contains the core data classes used throughout the application.
"""

from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class CloneRecord:
    """Represents a single clone record with count, timestamp, and unique clones."""

    count: int
    timestamp: str
    uniques: int

    def __str__(self) -> str:
        return f"{self.count} {self.timestamp} {self.uniques}"

    @classmethod
    def from_github_entry(cls, entry: Dict[str, Any]) -> "CloneRecord":
        """Create a CloneRecord from GitHub API response entry."""
        return cls(
            count=int(entry["count"]),
            timestamp=str(entry["timestamp"]),
            uniques=int(entry["uniques"]),
        )


@dataclass
class ViewRecord:
    """Represents a single view record with count, timestamp, and unique views."""

    count: int
    timestamp: str
    uniques: int

    def __str__(self) -> str:
        return f"{self.count} {self.timestamp} {self.uniques}"

    @classmethod
    def from_github_entry(cls, entry: Dict[str, Any]) -> "ViewRecord":
        """Create a ViewRecord from GitHub API response entry."""
        return cls(
            count=int(entry["count"]),
            timestamp=str(entry["timestamp"]),
            uniques=int(entry["uniques"]),
        )


@dataclass
class ReferrerRecord:
    """Represents a top traffic referrer over GitHub's rolling 14-day window."""

    referrer: str
    count: int
    uniques: int

    @classmethod
    def from_github_entry(cls, entry: Dict[str, Any]) -> "ReferrerRecord":
        """Create a ReferrerRecord from GitHub API response entry."""
        return cls(
            referrer=str(entry["referrer"]),
            count=int(entry["count"]),
            uniques=int(entry["uniques"]),
        )


@dataclass
class PopularPathRecord:
    """Represents a popular repository path over GitHub's rolling 14-day window."""

    path: str
    title: str
    count: int
    uniques: int

    @classmethod
    def from_github_entry(cls, entry: Dict[str, Any]) -> "PopularPathRecord":
        """Create a PopularPathRecord from GitHub API response entry."""
        return cls(
            path=str(entry["path"]),
            title=str(entry.get("title") or ""),
            count=int(entry["count"]),
            uniques=int(entry["uniques"]),
        )


@dataclass
class RepoSyncResult:
    """Structured outcome for syncing a single repository."""

    repo: str
    owner_type: str = "user"
    success: bool = True
    clones_updated: int = 0
    views_updated: int = 0
    referrers_updated: int = 0
    paths_updated: int = 0
    stars: Optional[int] = None
    forks: Optional[int] = None
    error: Optional[str] = None
