import re
import urllib.request
from datetime import datetime, timezone
from typing import Dict, Iterable, List

from ..domain import TaskDraft


def _unfold(text: str) -> List[str]:
    lines = text.replace("\r\n", "\n").split("\n")
    result: List[str] = []
    for line in lines:
        if line.startswith((" ", "\t")) and result:
            result[-1] += line[1:]
        else:
            result.append(line)
    return result


def _clean(value: str) -> str:
    return value.replace("\\n", "\n").replace("\\,", ",").replace("\\;", ";").strip()


def _datetime(value: str) -> datetime:
    value = value.strip()
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    if "T" in value:
        return datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    return datetime.strptime(value[:8], "%Y%m%d").replace(tzinfo=timezone.utc)


def parse_ical(text: str, source: str = "lms") -> List[TaskDraft]:
    events: List[TaskDraft] = []
    current: Dict[str, str] = {}
    active = False
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            active = True
            current = {}
            continue
        if line == "END:VEVENT":
            if active and current.get("UID") and current.get("SUMMARY"):
                due_raw = current.get("DTSTART", "")
                events.append(
                    TaskDraft(
                        source=source,
                        source_id=current["UID"],
                        title=_clean(current["SUMMARY"]),
                        details=_clean(current.get("DESCRIPTION", "")),
                        url=_clean(current.get("URL", "")),
                        due_at=_datetime(due_raw) if due_raw else None,
                        submission_method="ITMO LMS" if source == "lms" else "",
                    )
                )
            active = False
            continue
        if not active or ":" not in line:
            continue
        raw_key, value = line.split(":", 1)
        key = raw_key.split(";", 1)[0]
        if key in {"UID", "SUMMARY", "DESCRIPTION", "URL", "DTSTART"}:
            current[key] = value
    return events


def fetch_ical(url: str, source: str = "lms") -> List[TaskDraft]:
    req = urllib.request.Request(url, headers={"User-Agent": "ITMOStudyBot/0.1"})
    with urllib.request.urlopen(req, timeout=30) as response:
        text = response.read().decode("utf-8", errors="replace")
    return parse_ical(text, source=source)
