#!/usr/bin/env python3
"""
Database factory to switch between SQLite and Firestore based on environment.
"""

import logging
import os
from typing import Any, Optional

from .config import resolve_database_path


def get_database_manager(db_path: Optional[str] = None) -> Any:
    """
    Return appropriate database manager based on environment.

    Priority:
    1. If USE_FIRESTORE env var is set to 'true', use Firestore
    2. If running on GAE (GAE_ENV is set), use Firestore
    3. Otherwise, use SQLite (default)
    """
    logger = logging.getLogger(__name__)

    use_firestore = os.getenv("USE_FIRESTORE", "").lower() == "true"
    is_gae = os.getenv("GAE_ENV", "").startswith("standard")

    if (use_firestore or is_gae) and db_path is None:
        try:
            from .firestore_db import FirestoreDatabaseManager

            logger.info("Using Firestore database")
            return FirestoreDatabaseManager()
        except ImportError as e:
            logger.warning("Failed to import Firestore: %s. Falling back to SQLite.", e)
        except Exception as e:
            logger.warning("Failed to initialize Firestore: %s. Falling back to SQLite.", e)

    from .app import DatabaseManager

    resolved_path = resolve_database_path(db_path)
    logger.debug("Using SQLite database at %s", resolved_path)
    return DatabaseManager(resolved_path)
