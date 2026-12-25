from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, List

from .domain import Task


@dataclass(frozen=True)
class RankedTask:
    task: Task
    score: int
    reason: str


def rank_task(task: Task, now: datetime) -> RankedTask:
    score = 0
    reasons = []
    if task.due_at:
        remaining = task.due_at - now
        hours = remaining.total_seconds() / 3600
        if hours < 0:
            score += 1000
            reasons.append("просрочено")
        elif hours <= 24:
            score += 800
            reasons.append("дедлайн меньше чем через сутки")
        elif hours <= 72:
            score += 550
            reasons.append("дедлайн через 2–3 дня")
        elif hours <= 168:
            score += 300
            reasons.append("дедлайн на этой неделе")
        else:
            score += 100
    else:
        score += 40
        reasons.append("срок нужно уточнить")

    if task.one_attempt:
        score += 180
        reasons.append("одна попытка")
    if task.estimated_minutes >= 120:
        score += 130
        reasons.append("большая работа — лучше начать заранее")
    if task.planned_for and task.planned_for.date() <= now.date():
        score += 250
        reasons.append("запланировано на сегодня")

    return RankedTask(task, score, ", ".join(reasons[:2]) or "актуальная задача")


def today_plan(tasks: Iterable[Task], now: datetime, budget_minutes: int = 180) -> List[RankedTask]:
    ranked = []
    for task in tasks:
        if task.hidden_until and task.hidden_until > now:
            continue
        ranked.append(rank_task(task, now))
    ranked.sort(key=lambda item: (-item.score, item.task.due_at or datetime.max.replace(tzinfo=timezone.utc)))

    selected = []
    used = 0
    for item in ranked:
        urgent = item.score >= 550
        chunk = min(item.task.estimated_minutes, 90)
        if urgent or used + chunk <= budget_minutes:
            selected.append(item)
            used += chunk
    return selected


def urgent_tasks(tasks: Iterable[Task], now: datetime) -> List[RankedTask]:
    items = [rank_task(task, now) for task in tasks]
    return sorted((x for x in items if x.score >= 550), key=lambda x: -x.score)


def week_tasks(tasks: Iterable[Task], now: datetime) -> List[RankedTask]:
    limit = now + timedelta(days=7)
    items = [rank_task(task, now) for task in tasks if task.due_at and task.due_at <= limit]
    return sorted(items, key=lambda x: x.task.due_at or limit)

