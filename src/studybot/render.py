import html
from datetime import datetime
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from .domain import Task
from .planner import RankedTask


def _deadline(task: Task, tz: ZoneInfo) -> str:
    if not task.due_at:
        return "срок не указан"
    local = task.due_at.astimezone(tz)
    return local.strftime("%d.%m в %H:%M")


def task_text(item: RankedTask, tz: ZoneInfo, number: Optional[int] = None) -> str:
    task = item.task
    prefix = "{}. ".format(number) if number is not None else ""
    subject = "<b>{}</b>\n".format(html.escape(task.subject)) if task.subject else ""
    flags = []
    if task.one_attempt:
        flags.append("одна попытка")
    if task.estimated_minutes:
        flags.append("≈ {} мин".format(task.estimated_minutes))
    extra = " · ".join(flags)
    details = task.details.strip()
    if details and details != task.title:
        details = details[:2300] + ("…" if len(details) > 2300 else "")
        details_line = "\n📝 {}".format(html.escape(details))
    else:
        details_line = ""
    submission = "\n📤 Куда сдавать: {}".format(html.escape(task.submission_method)) if task.submission_method else ""
    origin = ""
    if task.source == "telegram":
        origin = ("\n🔗 <a href=\"{}\">Исходное сообщение</a>".format(html.escape(task.url, quote=True))
                  if task.url else "\n🔗 Источник: ссылка скрыта Telegram")
    return (
        "{}{}<b>{}</b>\n"
        "📅 Сдать: {}{}\n"
        "💡 Почему сегодня: {}{}{}{}"
    ).format(
        prefix,
        subject,
        html.escape(task.title),
        _deadline(task, tz),
        " · " + html.escape(extra) if extra else "",
        html.escape(item.reason),
        details_line,
        submission,
        origin,
    )


def list_text(title: str, items: Iterable[RankedTask], tz: ZoneInfo) -> str:
    material = list(items)
    if not material:
        return "<b>{}</b>\n\n✅ Ничего активного нет.".format(html.escape(title))
    chunks = ["<b>{}</b>".format(html.escape(title))]
    chunks.extend(task_text(item, tz, index) for index, item in enumerate(material, 1))
    return "\n\n".join(chunks)


def task_keyboard(task: Task, has_files: bool = False) -> dict:
    rows = []
    if task.url:
        rows.append([{"text": "🔗 Исходное сообщение" if task.source == "telegram" else "🔗 Открыть задание", "url": task.url}])
    if has_files:
        rows.append([{"text": "📎 Получить файлы", "callback_data": "files:{}".format(task.id)}])
    rows.append(
        [
            {"text": "✅ Выполнено", "callback_data": "done:{}".format(task.id)},
            {"text": "➡️ На завтра", "callback_data": "tomorrow:{}".format(task.id)},
        ]
    )
    rows.append([{"text": "🙈 Не показывать сегодня", "callback_data": "hide:{}".format(task.id)}])
    return {"inline_keyboard": rows}

