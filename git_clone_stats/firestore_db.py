#!/usr/bin/env python3
"""
Firestore database manager for Google App Engine / cloud deployment.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .models import CloneRecord, PopularPathRecord, ReferrerRecord, ViewRecord


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _utc_today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _safe_doc_id(prefix: str, *parts: Any) -> str:
    cleaned = [str(p).replace("/", "__") for p in parts]
    return f"{prefix}__{'__'.join(cleaned)}" if prefix else "__".join(cleaned)


def _normalize_user_id(user_id: Optional[int]) -> int:
    return int(user_id) if user_id is not None else 0


class FirestoreDatabaseManager:
    """Handles all database operations for repository statistics using Firestore."""

    def __init__(self, client: Any = None):
        if client is not None:
            self.db = client
        else:
            from google.cloud import firestore

            self.db = firestore.Client()
        self.logger = logging.getLogger(__name__)

    def __enter__(self) -> "FirestoreDatabaseManager":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        pass

    def setup_database(self) -> None:
        """Initialize collections - Firestore creates them automatically."""
        self.logger.debug("Firestore collections will be created automatically")

    def upsert_clone_records(
        self,
        repo: str,
        records: List[CloneRecord],
        user_id: Optional[int] = None,
    ) -> None:
        if not records:
            return
        uid = _normalize_user_id(user_id)
        batch = self.db.batch()
        collection = self.db.collection("clone_history")

        for record in records:
            doc_id = _safe_doc_id("", uid, repo, record.timestamp)
            doc_ref = collection.document(doc_id)
            batch.set(
                doc_ref,
                {
                    "repo": repo,
                    "timestamp": record.timestamp,
                    "count": record.count,
                    "uniques": record.uniques,
                    "user_id": uid,
                },
            )

        batch.commit()
        self.logger.info("Upserted %d clone records for %s", len(records), repo)

    def upsert_view_records(
        self,
        repo: str,
        records: List[ViewRecord],
        user_id: Optional[int] = None,
    ) -> None:
        if not records:
            return
        uid = _normalize_user_id(user_id)
        batch = self.db.batch()
        collection = self.db.collection("view_history")

        for record in records:
            doc_id = _safe_doc_id("", uid, repo, record.timestamp)
            doc_ref = collection.document(doc_id)
            batch.set(
                doc_ref,
                {
                    "repo": repo,
                    "timestamp": record.timestamp,
                    "count": record.count,
                    "uniques": record.uniques,
                    "user_id": uid,
                },
            )

        batch.commit()
        self.logger.info("Upserted %d view records for %s", len(records), repo)

    def upsert_referrer_records(
        self,
        repo: str,
        records: List[ReferrerRecord],
        snapshot_date: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> None:
        if not records:
            return
        uid = _normalize_user_id(user_id)
        snap = snapshot_date or _utc_today_str()
        batch = self.db.batch()
        collection = self.db.collection("referrer_snapshots")

        for record in records:
            doc_id = _safe_doc_id("", uid, repo, snap, record.referrer)
            batch.set(
                collection.document(doc_id),
                {
                    "repo": repo,
                    "snapshot_date": snap,
                    "referrer": record.referrer,
                    "count": record.count,
                    "uniques": record.uniques,
                    "user_id": uid,
                },
            )
        batch.commit()

    def upsert_popular_path_records(
        self,
        repo: str,
        records: List[PopularPathRecord],
        snapshot_date: Optional[str] = None,
        user_id: Optional[int] = None,
    ) -> None:
        if not records:
            return
        uid = _normalize_user_id(user_id)
        snap = snapshot_date or _utc_today_str()
        batch = self.db.batch()
        collection = self.db.collection("popular_path_snapshots")

        for record in records:
            doc_id = _safe_doc_id("", uid, repo, snap, record.path)
            batch.set(
                collection.document(doc_id),
                {
                    "repo": repo,
                    "snapshot_date": snap,
                    "path": record.path,
                    "title": record.title,
                    "count": record.count,
                    "uniques": record.uniques,
                    "user_id": uid,
                },
            )
        batch.commit()

    def update_repo_metadata(
        self,
        repo: str,
        star_count: int,
        forks_count: int = 0,
        open_issues_count: int = 0,
        user_id: Optional[int] = None,
    ) -> bool:
        uid = _normalize_user_id(user_id)
        doc_ref = self.db.collection("repo_stars").document(_safe_doc_id("", uid, repo))
        doc_ref.set(
            {
                "repo": repo,
                "star_count": int(star_count),
                "forks_count": int(forks_count),
                "open_issues_count": int(open_issues_count),
                "last_updated": _utc_now_iso(),
                "user_id": uid,
            },
            merge=True,
        )
        return True

    def update_repo_stars(
        self,
        repo: str,
        star_count: int,
        user_id: Optional[int] = None,
    ) -> bool:
        return self.update_repo_metadata(repo, star_count=star_count, user_id=user_id)

    def get_repo_metadata(self, repo: str, user_id: Optional[int] = None) -> Dict[str, Any]:
        uid = _normalize_user_id(user_id)
        doc = self.db.collection("repo_stars").document(_safe_doc_id("", uid, repo)).get()
        return doc.to_dict() if doc.exists else {}

    def upsert_aggregated_data(
        self,
        repo: str,
        total_clones: Optional[Tuple[int, int]],
        total_views: Optional[Tuple[int, int]],
    ) -> None:
        doc_ref = self.db.collection("aggregated_data").document(_safe_doc_id("", repo))
        data: Dict[str, Any] = {"repo": repo, "last_updated": _utc_now_iso()}
        if total_clones:
            data.update({"total_clones": total_clones[0], "unique_clones": total_clones[1]})
        if total_views:
            data.update({"total_views": total_views[0], "unique_views": total_views[1]})
        doc_ref.set(data, merge=True)

    def update_tracked_repo(
        self,
        repo_name: str,
        user_id: Optional[int] = None,
        error: Optional[str] = None,
    ) -> None:
        uid = _normalize_user_id(user_id)
        doc_ref = self.db.collection("tracked_repos").document(_safe_doc_id("", uid, repo_name))
        payload: Dict[str, Any] = {
            "repo_name": repo_name,
            "is_active": True,
            "user_id": uid,
            "last_sync_error": error[:500] if error else None,
        }
        if error is None:
            payload["last_sync"] = _utc_now_iso()
        doc_ref.set(payload, merge=True)

    def get_tracked_repos(self, user_id: Optional[int] = None) -> List[Dict[str, Any]]:
        uid = _normalize_user_id(user_id)
        repos: List[Dict[str, Any]] = []
        docs = (
            self.db.collection("tracked_repos")
            .where("is_active", "==", True)
            .stream()
        )
        for doc in docs:
            data = doc.to_dict() or {}
            doc_uid = _normalize_user_id(data.get("user_id"))
            if doc_uid != uid:
                continue
            repos.append(
                {
                    "repo_name": data.get("repo_name", doc.id),
                    "owner_type": data.get("owner_type", "user"),
                    "last_sync": data.get("last_sync"),
                    "last_sync_error": data.get("last_sync_error"),
                }
            )
        return sorted(repos, key=lambda r: r["repo_name"])

    def get_tracked_repo_names(self, user_id: Optional[int] = None) -> List[str]:
        return [repo["repo_name"] for repo in self.get_tracked_repos(user_id=user_id)]

    def add_tracked_repo(
        self,
        repo_name: str,
        owner_type: str = "user",
        user_id: Optional[int] = None,
    ) -> bool:
        uid = _normalize_user_id(user_id)
        doc_ref = self.db.collection("tracked_repos").document(_safe_doc_id("", uid, repo_name))
        doc_ref.set(
            {
                "repo_name": repo_name,
                "added_at": _utc_now_iso(),
                "is_active": True,
                "owner_type": owner_type,
                "user_id": uid,
                "last_sync_error": None,
            },
            merge=True,
        )
        return True

    def remove_tracked_repo(self, repo_name: str, user_id: Optional[int] = None) -> bool:
        uid = _normalize_user_id(user_id)
        doc_ref = self.db.collection("tracked_repos").document(_safe_doc_id("", uid, repo_name))
        doc_ref.set({"is_active": False}, merge=True)
        return True

    def _get_history(
        self,
        collection_name: str,
        repo: str,
        days: int = 30,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        uid = _normalize_user_id(user_id)
        query = self.db.collection(collection_name).where("repo", "==", repo)
        if days > 0:
            cutoff_date = (
                datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
                - timedelta(days=days)
            )
            cutoff_str = cutoff_date.isoformat().replace("+00:00", "Z")
            query = query.where("timestamp", ">=", cutoff_str)

        records = []
        for doc in query.order_by("timestamp").stream():
            data = doc.to_dict() or {}
            if _normalize_user_id(data.get("user_id")) == uid:
                records.append(data)
        return records

    def get_clone_history(
        self,
        repo: str,
        days: int = 30,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        return self._get_history("clone_history", repo, days=days, user_id=user_id)

    def get_view_history(
        self,
        repo: str,
        days: int = 30,
        user_id: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        return self._get_history("view_history", repo, days=days, user_id=user_id)

    def get_latest_referrers(
        self, repo: str, user_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        uid = _normalize_user_id(user_id)
        docs = [
            d.to_dict()
            for d in self.db.collection("referrer_snapshots").where("repo", "==", repo).stream()
            if _normalize_user_id((d.to_dict() or {}).get("user_id")) == uid
        ]
        if not docs:
            return []
        latest_date = max(d.get("snapshot_date", "") for d in docs)
        return sorted(
            [d for d in docs if d.get("snapshot_date") == latest_date],
            key=lambda d: d.get("count", 0),
            reverse=True,
        )

    def get_latest_popular_paths(
        self, repo: str, user_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        uid = _normalize_user_id(user_id)
        docs = [
            d.to_dict()
            for d in self.db.collection("popular_path_snapshots").where("repo", "==", repo).stream()
            if _normalize_user_id((d.to_dict() or {}).get("user_id")) == uid
        ]
        if not docs:
            return []
        latest_date = max(d.get("snapshot_date", "") for d in docs)
        return sorted(
            [d for d in docs if d.get("snapshot_date") == latest_date],
            key=lambda d: d.get("count", 0),
            reverse=True,
        )

    def get_aggregated_data(self, repo: str) -> Optional[Dict[str, Any]]:
        doc = self.db.collection("aggregated_data").document(_safe_doc_id("", repo)).get()
        return doc.to_dict() if doc.exists else None
