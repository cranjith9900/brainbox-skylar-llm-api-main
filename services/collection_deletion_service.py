limport json
import logging
import os
import shutil
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

INCOMPLETE_STATUSES = ("pending", "in_progress")


class CollectionDeletionService:
    """Coordinate collection deletions with crash-safe persistence."""

    def __init__(
        self,
        chroma_client: Any,
        conversation_history: Any,
        doc_root: str,
        db_path: Optional[str] = None,
    ) -> None:
        self.chroma_client = chroma_client
        self.conversation_history = conversation_history
        self.doc_root = doc_root
        self.db_path = db_path or os.getenv(
            "COLLECTION_DELETION_DB_PATH", "collection_deletions.db"
        )
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self) -> None:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS collection_deletion_jobs (
                    job_id TEXT PRIMARY KEY,
                    collection_id TEXT NOT NULL,
                    collection_name TEXT,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    container_name TEXT,
                    status TEXT NOT NULL,
                    error TEXT,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    metadata TEXT,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_deletion_status ON collection_deletion_jobs(status)"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_deletion_collection ON collection_deletion_jobs(collection_id)"
            )
            conn.commit()
            logger.info("Collection deletion tracker database initialized at %s", self.db_path)

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, Any]:
        data = dict(row)
        metadata_raw = data.get("metadata")
        data["metadata"] = json.loads(metadata_raw) if metadata_raw else {}
        return data

    def _get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM collection_deletion_jobs WHERE job_id = ?",
                (job_id,),
            )
            row = cursor.fetchone()
            return self._row_to_dict(row) if row else None

    def _update_status(
        self,
        job_id: str,
        status: str,
        *,
        error: Optional[str] = None,
        increment_retry: bool = False,
    ) -> None:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE collection_deletion_jobs
                   SET status = ?,
                       error = ?,
                       retry_count = retry_count + ?,
                       updated_at = CURRENT_TIMESTAMP
                 WHERE job_id = ?
                """,
                (status, error, 1 if increment_retry else 0, job_id),
            )
            conn.commit()

    def _insert_job(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO collection_deletion_jobs (
                    job_id,
                    collection_id,
                    collection_name,
                    tenant_id,
                    user_id,
                    container_name,
                    status,
                    error,
                    retry_count,
                    metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    payload["job_id"],
                    payload["collection_id"],
                    payload.get("collection_name"),
                    payload["tenant_id"],
                    payload["user_id"],
                    payload.get("container_name"),
                    "pending",
                    None,
                    json.dumps(payload.get("metadata") or {}),
                ),
            )
            conn.commit()
        job = self._get_job(payload["job_id"])
        if not job:  # pragma: no cover - should never happen
            raise RuntimeError("Failed to reload newly inserted deletion job")
        return job

    def create_or_get_job(
        self,
        *,
        collection_id: str,
        tenant_id: str,
        user_id: str,
        collection_name: Optional[str] = None,
        container_name: Optional[str] = None,
        reason: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Create a new deletion job or return the last unfinished one for the collection."""
        with self._lock:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT * FROM collection_deletion_jobs
                     WHERE collection_id = ? AND status IN (?, ?)
                     ORDER BY created_at DESC
                     LIMIT 1
                    """,
                    (collection_id, *INCOMPLETE_STATUSES),
                )
                row = cursor.fetchone()
                if row:
                    logger.info(
                        "Reusing existing deletion job %s for collection %s",
                        row["job_id"],
                        collection_id,
                    )
                    return self._row_to_dict(row)

            payload = {
                "job_id": str(uuid.uuid4()),
                "collection_id": collection_id,
                "collection_name": collection_name,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "container_name": container_name,
                "metadata": {
                    "reason": reason,
                    **(metadata or {}),
                },
            }
            job = self._insert_job(payload)
            logger.info(
                "Created deletion job %s for collection %s",
                job["job_id"],
                collection_id,
            )
            return job

    def execute_job(self, job_id: str) -> Dict[str, Any]:
        job = self._get_job(job_id)
        if not job:
            raise ValueError(f"Deletion job {job_id} not found")

        if job["status"] == "completed":
            return {"job": job, "actions": [], "status": "completed"}

        self._update_status(job_id, "in_progress", increment_retry=True)
        try:
            actions = self._perform_deletion(job)
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.error("Deletion job %s failed: %s", job_id, exc)
            self._update_status(job_id, "failed", error=str(exc))
            raise

        self._update_status(job_id, "completed", error=None)
        updated_job = self._get_job(job_id)
        return {"job": updated_job, "actions": actions, "status": "completed"}

    def resume_incomplete_jobs(self, max_retries: int = 3) -> List[Dict[str, Any]]:
        """Restart any jobs that were in-progress or pending before a crash."""
        resumed: List[Dict[str, Any]] = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT * FROM collection_deletion_jobs
                 WHERE status IN (?, ?)
                 ORDER BY created_at ASC
                """,
                INCOMPLETE_STATUSES,
            )
            rows = cursor.fetchall()

        for row in rows:
            job = self._row_to_dict(row)
            job_id = job["job_id"]
            retry_count = job.get("retry_count", 0)

            if retry_count >= max_retries:
                logger.warning(
                    "Skipping deletion job %s after %d retries. Marking as failed.",
                    job_id,
                    retry_count,
                )
                self._update_status(
                    job_id,
                    "failed",
                    error=f"Max retries ({max_retries}) exceeded during resume.",
                )
                continue

            try:
                result = self.execute_job(job_id)
                resumed.append({"job_id": job_id, "status": result["status"]})
                logger.info("Resumed deletion job %s (status=%s)", job_id, result["status"])
            except Exception as exc:  # pragma: no cover - logging only
                logger.error("Failed to resume deletion job %s: %s", job_id, exc)
        return resumed

    def _perform_deletion(self, job: Dict[str, Any]) -> List[Dict[str, Any]]:
        actions: List[Dict[str, Any]] = []
        collection_id = job["collection_id"]

        # Delete ChromaDB collection (idempotent)
        try:
            # Try to get collection first to see if it exists
            try:
                collection = self.chroma_client.get_collection(name=collection_id)
                
                # Get all IDs to delete in batches
                # This helps avoid OOM/CPU spikes with large collections
                # Only fetch IDs to minimize memory usage
                result = collection.get(include=['ids'])
                ids = result['ids']
                
                if ids:
                    # Smaller batch size to prevent CPU spikes
                    batch_size = 500
                    total_ids = len(ids)
                    logger.info(f"Deleting {total_ids} items from collection {collection_id} in batches of {batch_size}")
                    
                    for i in range(0, total_ids, batch_size):
                        batch_ids = ids[i:i + batch_size]
                        collection.delete(ids=batch_ids)
                
                # Now delete the empty collection
                self.chroma_client.delete_collection(name=collection_id)
                actions.append({
                    "action": "delete_chromadb_collection",
                    "status": "success",
                    "detail": f"Deleted collection and {len(ids)} items"
                })
                
            except Exception as e:
                # If get_collection fails, it might not exist or other error
                # Try direct delete as fallback if it wasn't a "not found" error
                error_msg = str(e).lower()
                if "not found" not in error_msg and "does not exist" not in error_msg:
                     logger.warning(f"Could not batch delete items, trying direct delete: {e}")
                     self.chroma_client.delete_collection(name=collection_id)
                     actions.append({
                        "action": "delete_chromadb_collection",
                        "status": "success",
                        "detail": "Deleted collection (direct)"
                    })
                else:
                    actions.append({
                        "action": "delete_chromadb_collection",
                        "status": "skipped",
                        "detail": "Collection already removed",
                    })

        except Exception as exc:
            message = str(exc).lower()
            if any(keyword in message for keyword in ["not found", "does not exist", "missing"]):
                actions.append({
                    "action": "delete_chromadb_collection",
                    "status": "skipped",
                    "detail": "Collection already removed",
                })
            else:
                raise

        # Clean up cached documents on disk
        container_name = job.get("container_name")
        if container_name:
            folder_action = self._delete_local_folder(container_name, collection_id)
            actions.append(folder_action)
        else:
            actions.append({
                "action": "delete_cached_documents",
                "status": "skipped",
                "detail": "No container name provided",
            })

        # Clear conversation history for the collection
        if self.conversation_history:
            cleared = self.conversation_history.clear_collection_history(
                collection_id, tenant_id=job.get("tenant_id")
            )
            actions.append({
                "action": "clear_conversation_history",
                "status": "success",
                "detail": f"Removed {cleared} messages",
            })
        else:
            actions.append({
                "action": "clear_conversation_history",
                "status": "skipped",
                "detail": "Conversation history store not configured",
            })

        return actions

    def _delete_local_folder(self, container_name: str, collection_id: str) -> Dict[str, Any]:
        target_dir = os.path.join(self.doc_root, container_name, collection_id)
        try:
            if os.path.exists(target_dir):
                shutil.rmtree(target_dir)
                action = {
                    "action": "delete_cached_documents",
                    "status": "success",
                    "detail": f"Removed {target_dir}",
                }
            else:
                action = {
                    "action": "delete_cached_documents",
                    "status": "skipped",
                    "detail": f"Directory {target_dir} not found",
                }

            container_dir = os.path.join(self.doc_root, container_name)
            if os.path.isdir(container_dir) and not os.listdir(container_dir):
                os.rmdir(container_dir)
                action["detail"] += "; removed empty container directory"

            return action
        except Exception as exc:
            return {
                "action": "delete_cached_documents",
                "status": "error",
                "detail": str(exc),
            }