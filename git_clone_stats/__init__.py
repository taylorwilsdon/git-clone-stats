"""
GitHub Repository Clone Statistics Tracker

Tracks and stores GitHub repository traffic statistics (clones, views, stars,
forks, referrers, and popular paths) in a SQLite or Firestore database.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("git-clone-stats")
except PackageNotFoundError:
    __version__ = "1.1.0"

__author__ = "Taylor Wilsdon"

from .app import DatabaseManager, GitHubStatsTracker, run_sync, run_sync_detailed
from .db_factory import get_database_manager
from .models import CloneRecord, PopularPathRecord, ReferrerRecord, RepoSyncResult, ViewRecord

__all__ = [
    "__version__",
    "GitHubStatsTracker",
    "DatabaseManager",
    "CloneRecord",
    "ViewRecord",
    "ReferrerRecord",
    "PopularPathRecord",
    "RepoSyncResult",
    "run_sync",
    "run_sync_detailed",
    "get_database_manager",
]
