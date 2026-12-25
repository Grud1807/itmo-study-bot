import re
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from ..db import Database
from ..domain import TaskDraft


TASK_WORDS = re.compile(
    r"(?:дз|домашн\w*|задан\w*|сдат\w*|дедлайн|тест|лаб\w*|повторит\w*|подготовит\w*|"
    r"изучит\w*|прочитат\w*|решит\w*|выполнит\w*|самостоятел\w*|контрольн\w*)",
    re.IGNORECASE,
)
DATE_CUE = re.compile(r"\b(?:до|по|к|срок(?:\s+сдачи)?|дедлайн|сдать|сдач[аи]|выполнить|заполнить|дз)\s*[:—-]?\s*$", re.IGNORECASE)
DATE_DDMM = re.compile(r"\b([0-3]?\d)[./]([01]?\d)(?:[./](\d{2,4}))?\b")
MONTHS = {
    "январ": 1,
    "феврал": 2,
    "март": 3,
    "апрел": 4,
    "мая": 5,
    "июн": 6,
    "июл": 7,
    "август": 8,
    "сентябр": 9,
    "октябр": 10,
    "ноябр": 11,
    "декабр": 12,
}
DATE_WORDS = re.compile(
    r"\b([0-3]?\d)\s+(" + "|".join(MONTHS) + r")[а-я]*(?:\s+(\d{4}))?\b",
    re.IGNORECASE,
)
TIME_WORDS = re.compile(r"\b(?:до|\u0432|\u043a)?\s*([01]?\d|2[0-3])[:.]([0-5]\d)\b", re.IGNORECASE)
MOSCOW = ZoneInfo("Europe/Moscow")


def infer_due_at(text: str, sent_at: datetime) -> Optional[datetime]:
    lower = text.lower()
    base = sent_at.astimezone(MOSCOW)
    time_match = TIME_WORDS.search(DATE_DDMM.sub(" ", text))
    due_hour = int(time_match.group(1)) if time_match else 23
    due_minute = int(time_match.group(2)) if time_match else 59
    relative = re.search(r"\b(послезавтра|завтра|сегодня)\b", lower)
    if relative:
        days = {"сегодня": 0, "завтра": 1, "послезавтра": 2}[relative.group()]
        return (base + timedelta(days=days)).replace(
            hour=due_hour, minute=due_minute, second=0, microsecond=0
        ).astimezone(timezone.utc)
    match = next((m for m in DATE_DDMM.finditer(text)
                  if DATE_CUE.search(text[max(0, m.start() - 35):m.start()])), None)
    word_match = next((m for m in DATE_WORDS.finditer(lower)
                       if DATE_CUE.search(lower[max(0, m.start() - 35):m.start()])), None)
    if not match and word_match:
        day = int(word_match.group(1))
        month_stem = word_match.group(2).lower()
        month = MONTHS[month_stem]
        raw_year = word_match.group(3)
        year = int(raw_year) if raw_year else base.year
        try:
            due = datetime(year, month, day, due_hour, due_minute, tzinfo=MOSCOW)
            if not raw_year and due < base - timedelta(days=30):
                due = due.replace(year=year + 1)
            return due.astimezone(timezone.utc)
        except ValueError:
            return None
    if match:
        day, month = int(match.group(1)), int(match.group(2))
        raw_year = match.group(3)
        year = int(raw_year) if raw_year else base.year
        if year < 100:
            year += 2000
        try:
            due = datetime(year, month, day, due_hour, due_minute, tzinfo=MOSCOW)
            if not raw_year and due < base - timedelta(days=30):
                due = due.replace(year=year + 1)
            return due.astimezone(timezone.utc)
        except ValueError:
            return None
    return None


def message_url(chat_id: int, message_id: int, username: str = "", topic_id: int = 0) -> str:
    if username:
        base = "https://t.me/{}/{}".format(username.lstrip("@"), message_id)
    elif str(chat_id).startswith("-100"):
        base = "https://t.me/c/{}/{}".format(str(abs(chat_id))[3:], message_id)
    else:
        return ""
    return base + ("?thread={}".format(topic_id) if topic_id else "")


def chat_url(chat_id: int, username: str = "") -> str:
    if username:
        return "https://t.me/{}".format(username.lstrip("@"))
    return message_url(chat_id, 1)


def draft_from_message(chat_id: int, chat_title: str, message_id: int, text: str,
                       sent_at: datetime, username: str = "", topic_id: int = 0) -> Optional[TaskDraft]:
    if not TASK_WORDS.search(text):
        return None
    cleaned = " ".join(text.split())
    title = cleaned[:160] + ("…" if len(cleaned) > 160 else "")
    url = message_url(chat_id, message_id, username, topic_id)
    one_attempt = bool(
        re.search(r"(?:одн\w*\s+попыт|попыт\w*\s*[-—:]?\s*одн\w*)", text, re.IGNORECASE)
    )
    return TaskDraft(
        source="telegram",
        source_id="{}:{}".format(chat_id, message_id),
        title=title,
        subject=chat_title,
        details=text,
        url=url,
        due_at=infer_due_at(text, sent_at),
        estimated_minutes=30 if "тест" in text.lower() else 60,
        one_attempt=one_attempt,
        source_url=chat_url(chat_id, username),
    )


TEST_GROUP = "ITMO Test"
BINDING = "telegram_test_binding"


class SetupError(Exception):
    """Safe to display in the terminal."""


def folder_key(title):
    title = getattr(title, "text", title)
    key = "".join(c for c in str(title).casefold() if c.isalnum())
    return "itmo" if key == "итмо" else key


async def resolve_test_group(client, settings, binding=""):
    """Only explicitly included groups are candidates. Never enumerate chat histories."""
    from telethon import types, utils
    from telethon.tl.functions.messages import GetDialogFiltersRequest

    me = await client.get_me()
    if not me or me.id != settings.owner_id or me.bot:
        raise SetupError("Аккаунт не совпадает с владельцем бота.")
    result = await client(GetDialogFiltersRequest())
    folders = getattr(result, "filters", result)
    if binding:
        folder_id, chat_id = map(int, binding.split(":"))
        matches = [f for f in folders if getattr(f, "id", None) == folder_id]
    else:
        matches = [f for f in folders if folder_key(getattr(f, "title", ""))
                   == folder_key(settings.telegram_folder_name)]
    if len(matches) != 1:
        raise SetupError("Не нашёл единственную папку ITMO. Проверь название и дубликаты.")
    folder = matches[0]
    excluded = {utils.get_peer_id(p) for p in getattr(folder, "exclude_peers", [])}
    peers = {}
    for peer in list(folder.include_peers) + list(folder.pinned_peers):
        if isinstance(peer, (types.InputPeerChat, types.InputPeerChannel)):
            key = utils.get_peer_id(peer)
            if key not in excluded and (not binding or key == chat_id):
                peers[key] = peer
    entities = await client.get_entity(list(peers.values())) if peers else []
    groups = [g for g in entities if (isinstance(g, types.Chat) or getattr(g, "megagroup", False))
              and not getattr(g, "left", False) and not getattr(g, "deactivated", False)
              and g.title.strip().casefold() == TEST_GROUP.casefold()
              and utils.get_peer_id(g) in peers]
    if len(groups) != 1:
        raise SetupError("Добавь ровно одну группу ITMO Test в папку ITMO вручную. Проверь её название.")
    return folder.id, utils.get_peer_id(groups[0]), groups[0]


async def read_new(client, db, chat_id, group):
    key = f"test_cursor:{chat_id}"
    cursor = db.source_cursor(key)
    if not cursor:
        # Fetch one ID as a starting point, never parse or save old text.
        latest = await client.get_messages(group, limit=1)
        db.update_source_state(key, str(latest[0].id if latest else 0))
        return 0
    count = 0
    async for msg in client.iter_messages(group, min_id=int(cursor), reverse=True):
        if msg.id <= int(cursor):
            continue
        draft = draft_from_message(chat_id, group.title, msg.id, msg.message or "",
                                   msg.date, getattr(group, "username", "") or "")
        if draft:
            db.upsert(draft)
            count += 1
        cursor = str(msg.id)
        db.update_source_state(key, cursor)
    return count


def user_client(settings):
    from telethon import TelegramClient
    return TelegramClient(settings.telegram_session_path, settings.telegram_api_id,
                          settings.telegram_api_hash, receive_updates=False)


async def sync_telegram_folder(settings, db: Database, api=None) -> int:
    binding = db.source_cursor(BINDING)
    if not binding or not settings.telegram_api_id or not settings.telegram_api_hash:
        return 0
    client = user_client(settings)
    try:
        await client.connect()
        _, chat_id, group = await resolve_test_group(client, settings, binding)
        count = await read_new(client, db, chat_id, group)
        db.update_source_state("telegram_folder")
        return count
    finally:
        await client.disconnect()
