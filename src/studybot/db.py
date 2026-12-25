import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, List, Optional

from .domain import Attachment, ScheduleEvent, Task, TaskDraft


SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    details TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    due_at TEXT,
    planned_for TEXT,
    estimated_minutes INTEGER NOT NULL DEFAULT 45,
    one_attempt INTEGER NOT NULL DEFAULT 0,
    submission_method TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    hidden_until TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(source, source_id)
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_due ON tasks(status, due_at);

CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    origin_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    file_id TEXT NOT NULL DEFAULT '',
    local_path TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    UNIQUE(task_id, origin_key)
);
CREATE TABLE IF NOT EXISTS source_chats (
    title TEXT PRIMARY KEY,
    url TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_state (
    source TEXT PRIMARY KEY,
    cursor TEXT NOT NULL DEFAULT '',
    last_success_at TEXT,
    last_error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS schedule_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    ends_at TEXT,
    teacher TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    UNIQUE(source, source_id)
);
CREATE INDEX IF NOT EXISTS idx_schedule_starts ON schedule_events(starts_at);
"""


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.astimezone(timezone.utc).isoformat() if value else None


def _dt(value: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(value) if value else None


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
            if "source_url" not in columns:
                conn.execute("ALTER TABLE tasks ADD COLUMN source_url TEXT NOT NULL DEFAULT ''")

    def upsert(self, draft: TaskDraft) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    source, source_id, title, subject, details, url, source_url, due_at,
                    estimated_minutes, one_attempt, submission_method,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, source_id) DO UPDATE SET
                    title=excluded.title,
                    subject=excluded.subject,
                    details=excluded.details,
                    url=excluded.url,
                    source_url=excluded.source_url,
                    due_at=excluded.due_at,
                    estimated_minutes=excluded.estimated_minutes,
                    one_attempt=excluded.one_attempt,
                    submission_method=excluded.submission_method,
                    updated_at=excluded.updated_at
                """,
                (
                    draft.source,
                    draft.source_id,
                    draft.title,
                    draft.subject,
                    draft.details,
                    draft.url,
                    draft.source_url,
                    _iso(draft.due_at),
                    draft.estimated_minutes,
                    int(draft.one_attempt),
                    draft.submission_method,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT id FROM tasks WHERE source=? AND source_id=?",
                (draft.source, draft.source_id),
            ).fetchone()
            return int(row["id"])

    def add_attachment(self, task_id: int, origin_key: str, kind: str,
                       file_id: str = "", local_path: str = "", name: str = "") -> None:
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO attachments(task_id, origin_key, kind, file_id, local_path, name)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id, origin_key) DO UPDATE SET
                kind=excluded.kind, file_id=excluded.file_id,
                local_path=excluded.local_path, name=excluded.name""",
                (task_id, origin_key, kind, file_id, local_path, name),
            )

    def attachments(self, task_id: int) -> List[Attachment]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM attachments WHERE task_id=? ORDER BY id", (task_id,)).fetchall()
        return [Attachment(int(r["id"]), int(r["task_id"]), str(r["kind"]),
                           str(r["file_id"]), str(r["local_path"]), str(r["name"])) for r in rows]

    def has_attachment(self, task_id: int, origin_key: str) -> bool:
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM attachments WHERE task_id=? AND origin_key=?",
                                (task_id, origin_key)).fetchone() is not None

    def attachment_origin(self, attachment_id: int) -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT origin_key FROM attachments WHERE id=?", (attachment_id,)).fetchone()
        return str(row["origin_key"]) if row else ""

    def remember_chat(self, title: str, url: str) -> None:
        if not title or not url:
            return
        with self.connect() as conn:
            conn.execute("INSERT INTO source_chats(title,url) VALUES (?,?) "
                         "ON CONFLICT(title) DO UPDATE SET url=excluded.url", (title, url))

    def source_chats(self) -> dict:
        with self.connect() as conn:
            return {str(r["title"]): str(r["url"]) for r in conn.execute("SELECT title,url FROM source_chats")}

    def active_tasks(self) -> List[Task]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE status='active' ORDER BY due_at IS NULL, due_at, id"
            ).fetchall()
        return [self._task(row) for row in rows]

    def get_task(self, task_id: int) -> Optional[Task]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return self._task(row) if row else None

    def task_id_by_source(self, source: str, source_id: str) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT id FROM tasks WHERE source=? AND source_id=?",
                               (source, source_id)).fetchone()
        return int(row["id"]) if row else 0

    def set_status(self, task_id: int, status: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE tasks SET status=?, updated_at=? WHERE id=?",
                (status, datetime.now(timezone.utc).isoformat(), task_id),
            )

    def plan_for(self, task_id: int, moment: Optional[datetime]) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE tasks SET planned_for=?, hidden_until=NULL, updated_at=? WHERE id=?",
                (_iso(moment), datetime.now(timezone.utc).isoformat(), task_id),
            )

    def hide_until(self, task_id: int, moment: datetime) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE tasks SET hidden_until=?, updated_at=? WHERE id=?",
                (_iso(moment), datetime.now(timezone.utc).isoformat(), task_id),
            )

    def update_source_state(self, source: str, cursor: str = "", error: str = "") -> None:
        success = None if error else datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO source_state(source, cursor, last_success_at, last_error)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(source) DO UPDATE SET
                    cursor=CASE WHEN excluded.cursor='' THEN source_state.cursor ELSE excluded.cursor END,
                    last_success_at=COALESCE(excluded.last_success_at, source_state.last_success_at),
                    last_error=excluded.last_error
                """,
                (source, cursor, success, error),
            )

    def source_cursor(self, source: str) -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT cursor FROM source_state WHERE source=?", (source,)).fetchone()
        return str(row["cursor"]) if row else ""

    def source_error(self, source: str) -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT last_error FROM source_state WHERE source=?", (source,)).fetchone()
        return str(row["last_error"]) if row else ""

    def upsert_schedule_event(
        self,
        source: str,
        source_id: str,
        title: str,
        starts_at: datetime,
        ends_at: Optional[datetime] = None,
        teacher: str = "",
        location: str = "",
        url: str = "",
    ) -> int:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO schedule_events(source, source_id, title, starts_at, ends_at, teacher, location, url)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, source_id) DO UPDATE SET
                    title=excluded.title,
                    starts_at=excluded.starts_at,
                    ends_at=excluded.ends_at,
                    teacher=excluded.teacher,
                    location=excluded.location,
                    url=excluded.url
                """,
                (source, source_id, title, _iso(starts_at), _iso(ends_at), teacher, location, url),
            )
            row = conn.execute(
                "SELECT id FROM schedule_events WHERE source=? AND source_id=?",
                (source, source_id),
            ).fetchone()
            return int(row["id"])

    def upcoming_schedule(self, start: datetime, end: datetime) -> List[ScheduleEvent]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM schedule_events
                WHERE starts_at >= ? AND starts_at < ?
                ORDER BY starts_at
                """,
                (_iso(start), _iso(end)),
            ).fetchall()
        return [
            ScheduleEvent(
                id=int(row["id"]),
                source=str(row["source"]),
                source_id=str(row["source_id"]),
                title=str(row["title"]),
                starts_at=_dt(row["starts_at"]),  # type: ignore[arg-type]
                ends_at=_dt(row["ends_at"]),
                teacher=str(row["teacher"]),
                location=str(row["location"]),
                url=str(row["url"]),
            )
            for row in rows
        ]

    @staticmethod
    def _task(row: sqlite3.Row) -> Task:
        return Task(
            id=int(row["id"]),
            source=str(row["source"]),
            source_id=str(row["source_id"]),
            title=str(row["title"]),
            subject=str(row["subject"]),
            details=str(row["details"]),
            url=str(row["url"]),
            due_at=_dt(row["due_at"]),
            planned_for=_dt(row["planned_for"]),
            estimated_minutes=int(row["estimated_minutes"]),
            one_attempt=bool(row["one_attempt"]),
            submission_method=str(row["submission_method"]),
            status=str(row["status"]),
            hidden_until=_dt(row["hidden_until"]),
            created_at=_dt(row["created_at"]),  # type: ignore[arg-type]
            updated_at=_dt(row["updated_at"]),  # type: ignore[arg-type]
            source_url=str(row["source_url"]),
        )
