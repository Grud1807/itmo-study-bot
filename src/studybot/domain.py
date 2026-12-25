from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class TaskDraft:
    source: str
    source_id: str
    title: str
    subject: str = ""
    details: str = ""
    url: str = ""
    due_at: Optional[datetime] = None
    estimated_minutes: int = 45
    one_attempt: bool = False
    submission_method: str = ""
    source_url: str = ""


@dataclass(frozen=True)
class Task:
    id: int
    source: str
    source_id: str
    title: str
    subject: str
    details: str
    url: str
    due_at: Optional[datetime]
    planned_for: Optional[datetime]
    estimated_minutes: int
    one_attempt: bool
    submission_method: str
    status: str
    hidden_until: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    source_url: str = ""


@dataclass(frozen=True)
class Attachment:
    id: int
    task_id: int
    kind: str
    file_id: str
    local_path: str
    name: str


@dataclass(frozen=True)
class ScheduleEvent:
    id: int
    source: str
    source_id: str
    title: str
    starts_at: datetime
    ends_at: Optional[datetime]
    teacher: str
    location: str
    url: str
