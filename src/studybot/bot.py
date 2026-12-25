import asyncio
import html
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import List
from zoneinfo import ZoneInfo

from .db import Database
from .domain import Task, TaskDraft
from .planner import rank_task, today_plan, urgent_tasks, week_tasks
from .render import list_text, task_keyboard, task_text
from .source_catalog import SOURCES
from .sources.telegram_folder import chat_url, draft_from_message, infer_due_at, message_url
from .telegram_api import TelegramAPI


LOGGER = logging.getLogger(__name__)


class StudyBot:
    def __init__(self, api: TelegramAPI, db: Database, owner_id: int, timezone_name: str, allowed_group_ids=()):
        self.api = api
        self.db = db
        self.owner_id = owner_id
        self.allowed_group_ids = frozenset(allowed_group_ids)
        self.tz = ZoneInfo(timezone_name)
        self.offset = 0
        self.refresh_event = asyncio.Event()
        self.media_groups = {}
        self.recent_tasks = {}

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    async def run(self) -> None:
        while True:
            try:
                updates = await self.api.updates(self.offset)
                for update in updates:
                    self.offset = max(self.offset, int(update["update_id"]) + 1)
                    await self.handle(update)
            except asyncio.CancelledError:
                raise
            except Exception:
                LOGGER.exception("Bot polling failed")
                await asyncio.sleep(5)

    async def handle(self, update: dict) -> None:
        message = update.get("message") or update.get("channel_post")
        if message:
            sender = int(message.get("from", {}).get("id", 0))
            chat = message.get("chat", {})
            chat_type = str(chat.get("type", ""))
            text = str(message.get("text") or message.get("caption") or "").strip()

            if chat_type == "private":
                if sender != self.owner_id:
                    return
                command = text.split("@", 1)[0].strip()
                if command.startswith("/") and not self._is_forwarded(message):
                    await self.command(command)
                    return
                if self._is_forwarded(message):
                    await self.ingest_forward(message, text)
                elif text:
                    await self.natural_query(text)
                return

            if chat_type in {"group", "supergroup", "channel"}:
                if int(chat.get("id", 0)) in self.allowed_group_ids:
                    await self.ingest_group_message(message, text)
        elif "callback_query" in update:
            callback = update["callback_query"]
            sender = int(callback.get("from", {}).get("id", 0))
            if sender != self.owner_id:
                await self.api.answer_callback(callback["id"], "Нет доступа")
                return
            await self.callback(callback)

    @staticmethod
    def _is_forwarded(message: dict) -> bool:
        return bool(
            message.get("forward_origin")
            or message.get("forward_from")
            or message.get("forward_from_chat")
            or message.get("forward_sender_name")
        )

    @staticmethod
    def _message_time(message: dict) -> datetime:
        return datetime.fromtimestamp(int(message.get("date", 0)), tz=timezone.utc)

    async def ingest_group_message(self, message: dict, text: str) -> None:
        chat = message.get("chat", {})
        chat_id = int(chat.get("id", 0))
        chat_title = str(chat.get("title") or chat.get("username") or "Telegram")
        message_id = int(message.get("message_id", 0))
        username = str(chat.get("username") or "")
        topic_id = int(message.get("message_thread_id") or 0)
        self.db.remember_chat(chat_title, message_url(chat_id, message_id, username, topic_id))
        draft = draft_from_message(
            chat_id,
            chat_title,
            message_id,
            text,
            self._message_time(message),
            username,
            topic_id,
        )
        task_id = self.db.upsert(draft) if draft else self._related_task(message, chat_id)
        if not task_id:
            return
        if message.get("media_group_id"):
            self.media_groups[(chat_id, str(message["media_group_id"]))] = task_id
        if draft:
            self.recent_tasks[(chat_id, topic_id, int(message.get("from", {}).get("id", 0)))] = (
                task_id, self._message_time(message))
        origin_key = "{}:{}".format(chat_id, message_id)
        has_new_file = self._remember_attachment(task_id, message, origin_key)
        task = self.db.get_task(task_id)
        if task and draft:
            await self.api.send_message(
                self.owner_id,
                "<b>📥 Новое задание из Telegram</b>\n\n" + task_text(rank_task(task, self.now()), self.tz),
                task_keyboard(task, bool(self.db.attachments(task.id))),
            )
        if has_new_file:
            await self.send_files(task_id, origin_key)

    def _related_task(self, message: dict, chat_id: int) -> int:
        album = message.get("media_group_id")
        if album and (chat_id, str(album)) in self.media_groups:
            return self.media_groups[(chat_id, str(album))]
        reply = message.get("reply_to_message") or {}
        parent_id = int(reply.get("message_id") or 0)
        if parent_id:
            return self.db.task_id_by_source("telegram", "{}:{}".format(chat_id, parent_id))
        if any(message.get(key) for key in ("document", "photo", "video", "audio")):
            key = (chat_id, int(message.get("message_thread_id") or 0),
                   int(message.get("from", {}).get("id", 0)))
            recent = self.recent_tasks.get(key)
            if recent and timedelta(0) <= self._message_time(message) - recent[1] <= timedelta(minutes=10):
                return recent[0]
        return 0

    def _remember_attachment(self, task_id: int, message: dict, origin_key: str) -> bool:
        kind = ""
        media = {}
        for candidate in ("document", "video", "audio", "animation"):
            if message.get(candidate):
                kind, media = candidate, message[candidate]
                break
        if not kind and message.get("photo"):
            kind, media = "photo", message["photo"][-1]
        if kind and media.get("file_id"):
            self.db.add_attachment(task_id, origin_key, kind,
                                   file_id=str(media["file_id"]), name=str(media.get("file_name") or ""))
            return True
        return False

    async def ingest_forward(self, message: dict, text: str) -> None:
        album = message.get("media_group_id")
        if not text and album and (self.owner_id, str(album)) in self.media_groups:
            task_id = self.media_groups[(self.owner_id, str(album))]
            origin_key = "forward:{}".format(message.get("message_id", 0))
            if self._remember_attachment(task_id, message, origin_key):
                await self.send_files(task_id, origin_key)
            return
        origin = message.get("forward_origin") or {}
        origin_chat = origin.get("chat") or message.get("forward_from_chat") or {}
        origin_message_id = int(origin.get("message_id") or message.get("forward_from_message_id") or 0)
        chat_id = int(origin_chat.get("id", 0))
        chat_title = str(
            origin_chat.get("title")
            or origin_chat.get("username")
            or message.get("forward_sender_name")
            or "Переслано в бот"
        )
        username = str(origin_chat.get("username") or "")
        if chat_id and origin_message_id:
            self.db.remember_chat(chat_title, message_url(chat_id, origin_message_id, username))
        sent_at = datetime.fromtimestamp(
            int(origin.get("date") or message.get("forward_date") or message.get("date", 0)),
            tz=timezone.utc,
        )

        draft = None
        if chat_id and origin_message_id and text:
            draft = draft_from_message(chat_id, chat_title, origin_message_id, text, sent_at, username)
        if not draft:
            cleaned = " ".join(text.split()) or "Файл или материал из Telegram"
            source_id = (
                "{}:{}".format(chat_id, origin_message_id)
                if chat_id and origin_message_id
                else "forward:{}".format(message.get("message_id", 0))
            )
            url = message_url(chat_id, origin_message_id, username)
            draft = TaskDraft(
                source="telegram",
                source_id=source_id,
                title=cleaned[:160] + ("…" if len(cleaned) > 160 else ""),
                subject=chat_title,
                details=text or cleaned,
                url=url,
                due_at=infer_due_at(text, sent_at),
                estimated_minutes=30 if "тест" in text.lower() else 60,
                one_attempt="одна попытка" in text.lower(),
                source_url=chat_url(chat_id, username),
            )

        task_id = self.db.upsert(draft)
        if album:
            self.media_groups[(self.owner_id, str(album))] = task_id
        origin_key = "forward:{}".format(message.get("message_id", 0))
        has_new_file = self._remember_attachment(task_id, message, origin_key)
        task = self.db.get_task(task_id)
        if task:
            await self.api.send_message(
                self.owner_id,
                "<b>✅ Добавил пересланное задание</b>\n\n" + task_text(rank_task(task, self.now()), self.tz),
                task_keyboard(task, bool(self.db.attachments(task.id))),
            )
        if has_new_file:
            await self.send_files(task_id, origin_key)

    async def command(self, command: str) -> None:
        if command in {"/start", "/help"}:
            await self.api.send_message(
                self.owner_id,
                "<b>Учебный помощник ИТМО</b>\n\n"
                "/today — план на сегодня\n"
                "/urgent — срочное и просроченное\n"
                "/deadlines — календарь сроков\n"
                "/tasks — все активные задачи\n"
                "/week — ближайшие 7 дней\n"
                "/schedule — пары на сегодня и завтра\n"
                "/groups — где смотреть ДЗ\n"
                "/labs — назначенные лабораторные\n"
                "/topics — что изучить и повторить\n"
                "/refresh — обновить источники\n\n"
                "Можно переслать сюда сообщение с заданием — я добавлю его в список. "
                "Для автоматического чтения группы "
                "сначала подключи её через локальную настройку.",
            )
        elif command == "/today":
            await self.send_items("🎯 План на сегодня", today_plan(self.db.active_tasks(), self.now()))
        elif command == "/urgent":
            await self.send_items("🔥 Срочно", urgent_tasks(self.db.active_tasks(), self.now()))
        elif command == "/week":
            await self.send_items("🗓 Ближайшие 7 дней", week_tasks(self.db.active_tasks(), self.now()))
        elif command in {"/tasks", "/deadlines"}:
            tasks = self.db.active_tasks()
            tasks.sort(key=lambda task: task.due_at or datetime.max.replace(tzinfo=timezone.utc))
            await self.send_items("📋 Все активные задачи", [rank_task(t, self.now()) for t in tasks])
        elif command == "/schedule":
            await self.send_schedule()
        elif command == "/labs":
            await self.send_filtered_tasks("🧪 Лабораторные", r"\bлаб\w*")
        elif command == "/topics":
            await self.send_filtered_tasks("📖 Что изучить и повторить", r"изуч\w*|повтор\w*|прочит\w*|подготов\w*")
        elif command in {"/groups", "/sources"}:
            await self.send_groups()
        elif command == "/refresh":
            self.refresh_event.set()
            await self.api.send_message(self.owner_id, "🔄 Обновляю все подключённые источники…")
        elif command.startswith("/"):
            await self.api.send_message(self.owner_id, "Неизвестная команда. Открой /help.")

    async def natural_query(self, text: str) -> None:
        lower = text.casefold()
        if "групп" in lower or "где смотреть" in lower:
            await self.send_groups()
            return
        subject = "python" if "питон" in lower or "python" in lower else ""
        if "лаб" in lower:
            await self.send_filtered_tasks("🧪 Лабораторные", r"\bлаб\w*", subject)
        elif "изуч" in lower or "повтор" in lower or "темы" in lower:
            await self.send_filtered_tasks("📖 Что изучить и повторить", r"изуч\w*|повтор\w*|прочит\w*|подготов\w*", subject)
        elif "задач" in lower or "домаш" in lower or "дз" in lower:
            await self.command("/tasks")
        else:
            await self.api.send_message(self.owner_id, "Открой /help: я покажу задачи, лабораторные, темы и ссылки на группы.")

    async def send_filtered_tasks(self, title: str, pattern: str, subject: str = "") -> None:
        tasks = [task for task in self.db.active_tasks()
                 if re.search(pattern, task.title + " " + task.details, re.IGNORECASE)
                 and (not subject or subject in (task.subject + " " + task.title).casefold())]
        await self.send_items(title, [rank_task(task, self.now()) for task in tasks])

    async def send_schedule(self) -> None:
        start = self.now()
        events = self.db.upcoming_schedule(start - timedelta(hours=6), start + timedelta(days=2))
        if not events:
            await self.api.send_message(self.owner_id, "<b>📆 Расписание</b>\n\nБлижайшие пары пока не загружены.")
            return
        lines = ["<b>📆 Сегодня и завтра</b>"]
        for event in events:
            local = event.starts_at.astimezone(self.tz)
            place = event.location or event.url or "место не указано"
            lines.append("<b>{}</b> · {}\n{}\n{}".format(local.strftime("%d.%m %H:%M"), event.title, event.teacher, place))
        await self.api.send_message(self.owner_id, "\n\n".join(lines))

    async def send_groups(self) -> None:
        known = self.db.source_chats()
        lines = ["<b>📚 Где смотреть задания</b>"]
        for source in SOURCES:
            url = known.get("{} → {}".format(source.chat, source.topic)) if source.topic else ""
            url = url or known.get(source.chat)
            if not url:
                url = next((link for name, link in known.items()
                            if source.chat.casefold() in name.casefold()), "")
            label = html.escape(source.chat)
            link = "<a href=\"{}\">{}</a>".format(html.escape(url, quote=True), label) if url else label
            topic = " → {}".format(html.escape(source.topic)) if source.topic else ""
            lines.append("• <b>{}</b>: {}{}".format(html.escape(source.subject), link, topic))
        lines.append("\nСсылки на закрытые чаты появляются после получения сообщения из них.")
        await self.api.send_message(self.owner_id, "\n".join(lines))

    async def send_files(self, task_id: int, origin_key: str = "") -> None:
        files = self.db.attachments(task_id)
        if origin_key:
            files = [f for f in files if self.db.attachment_origin(f.id) == origin_key]
        for index, attachment in enumerate(files, 1):
            try:
                await self.api.send_attachment(self.owner_id, attachment.kind,
                                               attachment.file_id, attachment.local_path,
                                               attachment.name or "Материал к заданию №{}".format(task_id))
            except Exception:
                LOGGER.exception("Could not deliver attachment %s for task %s", index, task_id)
                await self.api.send_message(self.owner_id, "Не удалось отправить файл к заданию №{}. Открой исходное сообщение.".format(task_id))

    async def send_items(self, title: str, items: List) -> None:
        source_error = self.db.source_error("telegram_folder")
        warning = "\n⚠️ {}. Список может быть неполным.".format(html.escape(source_error)) if source_error else ""
        if not items:
            await self.api.send_message(self.owner_id, list_text(title, [], self.tz) + warning)
            return
        await self.api.send_message(self.owner_id, "<b>{}</b>\nНайдено: {}{}".format(title, len(items), warning))
        for item in items[:20]:
            await self.api.send_message(self.owner_id, task_text(item, self.tz),
                                        task_keyboard(item.task, bool(self.db.attachments(item.task.id))))
        if len(items) > 20:
            await self.api.send_message(self.owner_id, "Ещё {} задач. Показаны первые 20.".format(len(items) - 20))

    async def callback(self, callback: dict) -> None:
        data = str(callback.get("data", ""))
        try:
            action, raw_id = data.split(":", 1)
            task_id = int(raw_id)
        except ValueError:
            await self.api.answer_callback(callback["id"], "Неверная кнопка")
            return
        task = self.db.get_task(task_id)
        if not task:
            await self.api.answer_callback(callback["id"], "Задача уже удалена")
            return
        if action == "files":
            await self.api.answer_callback(callback["id"], "Отправляю файлы")
            await self.send_files(task_id)
            return
        if action == "done":
            self.db.set_status(task_id, "done")
            text = "Готово ✅"
        elif action == "tomorrow":
            tomorrow = (self.now() + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
            self.db.plan_for(task_id, tomorrow)
            self.db.hide_until(task_id, tomorrow)
            text = "Перенесено на завтра"
        elif action == "hide":
            tomorrow = (self.now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            self.db.hide_until(task_id, tomorrow)
            text = "Скрыто до завтра"
        else:
            text = "Неизвестное действие"
        await self.api.answer_callback(callback["id"], text)
