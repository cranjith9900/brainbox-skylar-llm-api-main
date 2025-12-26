import asyncio
import contextvars
import logging
import os
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import WebSocket

JobContext = Dict[str, Optional[str]]
_job_context: contextvars.ContextVar[Optional[JobContext]] = contextvars.ContextVar(
    "job_log_context", default=None
)


def set_job_log_context(
    *,
    tenant_id: str,
    collection_id: str,
    user_id: Optional[str],
    job_run_id: Optional[str]
) -> contextvars.Token[Optional[JobContext]]:
    """Push a job logging context for downstream log records."""
    context: JobContext = {
        "tenant_id": tenant_id,
        "collection_id": collection_id,
        "user_id": user_id,
        "job_run_id": job_run_id,
    }
    return _job_context.set(context)


def reset_job_log_context(token: contextvars.Token[Optional[JobContext]]) -> None:
    """Reset the job logging context."""
    _job_context.reset(token)


def get_job_log_context() -> Optional[JobContext]:
    """Get the active job logging context, if any."""
    return _job_context.get()


def format_job_context_prefix() -> str:
    """Return a human-readable prefix that includes the active job context."""
    context = get_job_log_context()
    if not context:
        return ""

    tenant = context.get("tenant_id") or "unknown-tenant"
    collection = context.get("collection_id") or "unknown-collection"
    user = context.get("user_id") or "anonymous"
    job_run = context.get("job_run_id") or "default"
    return f"[tenant={tenant} collection={collection} user={user} job={job_run}] "


class JobContextLoggerAdapter(logging.LoggerAdapter):
    """Logger adapter that prefixes every message with the current job context."""

    def process(self, msg: str, kwargs: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:  # type: ignore[override]
        prefix = format_job_context_prefix()
        if prefix:
            msg = f"{prefix}{msg}"
        return msg, kwargs


def get_job_context_logger(name: str) -> JobContextLoggerAdapter:
    """Return a logger adapter that automatically includes job context information."""
    return JobContextLoggerAdapter(logging.getLogger(name), {})


class JobContextFilter(logging.Filter):
    """Inject the active job context into log records if present."""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: D401
        context = get_job_log_context()
        if context:
            for key, value in context.items():
                setattr(record, key, value)
            record.job_key = IndexingLogStreamer.make_job_key(
                tenant_id=context["tenant_id"],
                collection_id=context["collection_id"],
                user_id=context.get("user_id"),
                job_run_id=context.get("job_run_id"),
            )
        return True


class IndexingLogStore:
    """SQLite-backed persistence for indexing logs per job."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or os.getenv("INDEXING_LOG_DB_PATH", "indexing_logs.db")
        self.max_history_per_job = int(os.getenv("INDEXING_LOG_HISTORY_LIMIT", "500"))
        self._init_db()

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS indexing_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_key TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    collection_id TEXT NOT NULL,
                    user_id TEXT,
                    job_run_id TEXT,
                    level TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """CREATE INDEX IF NOT EXISTS idx_logs_jobkey_id ON indexing_logs(job_key, id DESC)"""
            )
            conn.commit()

    def append(
        self,
        *,
        job_key: str,
        tenant_id: str,
        collection_id: str,
        user_id: Optional[str],
        job_run_id: Optional[str],
        level: str,
        message: str,
        created_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        timestamp = created_at or datetime.utcnow().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                INSERT INTO indexing_logs (job_key, tenant_id, collection_id, user_id, job_run_id, level, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (job_key, tenant_id, collection_id, user_id, job_run_id, level, message, timestamp),
            )
            if self.max_history_per_job > 0:
                conn.execute(
                    """
                    DELETE FROM indexing_logs
                    WHERE job_key = ? AND id NOT IN (
                        SELECT id FROM indexing_logs
                        WHERE job_key = ?
                        ORDER BY id DESC
                        LIMIT ?
                    )
                    """,
                    (job_key, job_key, self.max_history_per_job),
                )
            conn.commit()

            entry_id = cursor.lastrowid

            return {
                "id": entry_id,
            "job_key": job_key,
            "tenant_id": tenant_id,
            "collection_id": collection_id,
            "user_id": user_id,
            "job_run_id": job_run_id,
            "level": level,
            "message": message,
            "created_at": timestamp,
        }

    def recent(self, job_key: str, limit: int = 200) -> List[Dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                SELECT id, job_key, tenant_id, collection_id, user_id, job_run_id, level, message, created_at
                FROM indexing_logs
                WHERE job_key = ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (job_key, limit),
            )
            rows = cursor.fetchall()
        return [
            {
                "id": row[0],
                "job_key": row[1],
                "tenant_id": row[2],
                "collection_id": row[3],
                "user_id": row[4],
                "job_run_id": row[5],
                "level": row[6],
                "message": row[7],
                "created_at": row[8],
            }
            for row in rows
        ]

    def latest_id(self, job_key: str) -> int:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                "SELECT COALESCE(MAX(id), 0) FROM indexing_logs WHERE job_key = ?",
                (job_key,),
            )
            row = cursor.fetchone()
        return int(row[0] or 0)

    def fetch_after(self, job_key: str, after_id: int, limit: int = 200) -> List[Dict[str, Any]]:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                SELECT id, job_key, tenant_id, collection_id, user_id, job_run_id, level, message, created_at
                FROM indexing_logs
                WHERE job_key = ? AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (job_key, after_id, limit),
            )
            rows = cursor.fetchall()
        return [
            {
                "id": row[0],
                "job_key": row[1],
                "tenant_id": row[2],
                "collection_id": row[3],
                "user_id": row[4],
                "job_run_id": row[5],
                "level": row[6],
                "message": row[7],
                "created_at": row[8],
            }
            for row in rows
        ]


class IndexingLogStreamer:
    """Manages websocket clients and relays log entries to them."""

    def __init__(self, store: Optional[IndexingLogStore] = None) -> None:
        self.store = store or IndexingLogStore()
        self.connections: Dict[str, List[WebSocket]] = {}
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.poll_interval = float(os.getenv("INDEXING_LOG_POLL_INTERVAL", "1.0"))

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    async def stream_from_store(
        self,
        websocket: WebSocket,
        job_key: str,
        *,
        start_after_id: Optional[int] = None,
    ) -> None:
        last_seen_id = start_after_id if start_after_id is not None else self.store.latest_id(job_key)
        while True:
            new_entries = self.store.fetch_after(job_key, last_seen_id, limit=200)
            for entry in new_entries:
                last_seen_id = entry["id"]
                await websocket.send_json({"type": "log", **entry})
            await asyncio.sleep(self.poll_interval)

    @staticmethod
    def make_job_key(
        *,
        tenant_id: Optional[str],
        collection_id: Optional[str],
        user_id: Optional[str],
        job_run_id: Optional[str],
    ) -> Optional[str]:
        if not tenant_id or not collection_id:
            return None
        user_part = user_id or "anonymous"
        run_part = job_run_id or "default"
        return f"{tenant_id}:{collection_id}:{user_part}:{run_part}"

    async def register(self, job_key: str, websocket: WebSocket) -> None:
        clients = self.connections.setdefault(job_key, [])
        if websocket not in clients:
            clients.append(websocket)

    def unregister(self, job_key: str, websocket: WebSocket) -> None:
        clients = self.connections.get(job_key)
        if not clients:
            return
        if websocket in clients:
            clients.remove(websocket)
        if not clients:
            self.connections.pop(job_key, None)

    async def send_backlog(self, websocket: WebSocket, job_key: str, limit: int = 200) -> None:
        history = self.store.recent(job_key, limit=limit)
        for entry in history:
            await websocket.send_json({"type": "history", **entry})

    async def broadcast(self, job_key: str, payload: Dict[str, Any]) -> None:
        clients = list(self.connections.get(job_key, []))
        if not clients:
            return
        disconnected: List[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_json({"type": "log", **payload})
            except Exception:
                disconnected.append(ws)
        for ws in disconnected:
            self.unregister(job_key, ws)


class IndexingLogHandler(logging.Handler):
    """Logging handler that persists and streams job-scoped logs."""

    def __init__(self, streamer: IndexingLogStreamer) -> None:
        super().__init__()
        self.streamer = streamer
        self.formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D401
        tenant_id = getattr(record, "tenant_id", None)
        collection_id = getattr(record, "collection_id", None)
        if not tenant_id or not collection_id:
            return

        user_id = getattr(record, "user_id", None)
        job_run_id = getattr(record, "job_run_id", None)
        job_key = getattr(record, "job_key", None) or self.streamer.make_job_key(
            tenant_id=tenant_id,
            collection_id=collection_id,
            user_id=user_id,
            job_run_id=job_run_id,
        )
        if not job_key:
            return

        message = self.format(record)
        payload = self.streamer.store.append(
            job_key=job_key,
            tenant_id=tenant_id,
            collection_id=collection_id,
            user_id=user_id,
            job_run_id=job_run_id,
            level=record.levelname,
            message=message,
        )

        if self.streamer.loop:
            try:
                asyncio.run_coroutine_threadsafe(
                    self.streamer.broadcast(job_key, payload), self.streamer.loop
                )
            except RuntimeError:
                logging.getLogger(__name__).debug("No event loop available for log broadcast")
