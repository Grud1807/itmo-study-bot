"""Local interactive setup for the ITMO Test group."""
import asyncio
import fcntl
import os
import sys
from getpass import getpass
from urllib.error import HTTPError
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from studybot.db import Database
from studybot.bot import StudyBot
from studybot.telegram_api import TelegramAPI
from studybot.settings import Settings
from studybot.planner import rank_task
from studybot.render import task_keyboard, task_text
from studybot.sources.telegram_folder import (
    BINDING, SetupError, read_new, resolve_test_group, user_client,
)


async def setup(settings, db):
    if not all((settings.telegram_api_id, settings.telegram_api_hash,
                settings.owner_id, settings.bot_token)):
        raise SetupError("Проверь настройки Telegram в .env.")
    Path(settings.telegram_session_path).parent.mkdir(parents=True, exist_ok=True)
    client = user_client(settings)
    try:
        await client.start(
            phone=lambda: input("Номер Telegram с кодом страны (+7…): ").strip(),
            code_callback=lambda: getpass("Код из Telegram (ввод скрыт): ").strip(),
            password=lambda: getpass("Пароль двухэтапной проверки (ввод скрыт): "),
        )
        binding = db.source_cursor(BINDING)
        folder_id, chat_id, group = await resolve_test_group(client, settings, binding)
        if not binding:
            if input(f"Подключить только ITMO Test (ID {chat_id})? [да/нет] ").strip().casefold() != "да":
                raise SetupError("Подключение отменено.")
            await read_new(client, db, chat_id, group)
            db.update_source_state(BINDING, f"{folder_id}:{chat_id}")
    finally:
        await client.disconnect()


async def main():
    os.chdir(ROOT)
    os.umask(0o077)
    settings = Settings.from_env()
    testing = "--test" in sys.argv
    path = ROOT / "data" / "itmo-test.sqlite3" if testing else settings.database_path
    db = Database(path)
    db.initialize()
    if testing:
        lock = (path.parent / "itmo-test.lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SetupError("ITMO Test уже работает. Отправь /tasks боту.")
    await setup(settings, db)
    print("ITMO Test подключена.")
    if testing:
        api = TelegramAPI(settings.bot_token)
        info = await api.call("getMe")
        bot = StudyBot(api, db, settings.owner_id, settings.timezone)
        print("1. Отправь в ITMO Test: ДЗ по Python: сдать лабораторную завтра в 18:00")
        print(f"2. Задание придёт автоматически. Для проверки открой https://t.me/{info['result']['username']} и отправь /tasks")
        print("Оставь окно открытым. Для остановки нажми Ctrl+C.")
        await run_test(bot, settings, db)


async def notify_new(bot, db, chat_id):
    key = f"test_notified:{chat_id}"
    last = int(db.source_cursor(key) or 0)
    for task in sorted(db.active_tasks(), key=lambda t: t.id):
        if task.id <= last or task.source != "telegram" or not task.source_id.startswith(f"{chat_id}:"):
            continue
        await bot.api.send_message(
            bot.owner_id, "<b>Новое задание · ITMO Test</b>\n" +
            task_text(rank_task(task, bot.now()), bot.tz), task_keyboard(task))
        db.update_source_state(key, str(task.id))
        print("Карточка отправлена владельцу.", flush=True)


async def run_test(bot, settings, db):
    client = user_client(settings)
    try:
        await client.connect()
        binding = db.source_cursor(BINDING)
        if not binding:
            raise SetupError("Сначала подтверди группу ITMO Test.")
        _, chat_id, group = await resolve_test_group(client, settings, binding)
        # Poll only the confirmed group. Recheck membership every minute.
        checked = asyncio.get_running_loop().time()
        while True:
            try:
                if asyncio.get_running_loop().time() - checked >= 60:
                    _, chat_id, group = await resolve_test_group(client, settings, binding)
                    checked = asyncio.get_running_loop().time()
                await read_new(client, db, chat_id, group)
                await notify_new(bot, db, chat_id)
                updates = await bot.api.updates(bot.offset)
                await handle_updates(bot, db, client, chat_id, group, updates)
            except HTTPError:
                raise
            except (OSError, asyncio.TimeoutError) as exc:
                print("Ошибка сети, повтор через 10 секунд:", type(exc).__name__, flush=True)
                await asyncio.sleep(10)
                if not client.is_connected():
                    await client.connect()
    finally:
        await client.disconnect()


async def handle_updates(bot, db, client, chat_id, group, updates):
    for update in updates:
        bot.offset = int(update["update_id"]) + 1
        if "callback_query" in update:
            await bot.handle(update)
            continue
        msg = update.get("message", {})
        if (msg.get("chat", {}).get("type") != "private"
                or msg.get("from", {}).get("id") != bot.owner_id
                or bot._is_forwarded(msg)):
            continue
        command = msg.get("text", "").strip()
        if command in ("/tasks", "/refresh", "/today"):
            await read_new(client, db, chat_id, group)
            await bot.command("/today" if command == "/today" else "/tasks")
        elif command in ("/start", "/help"):
            await bot.api.send_message(bot.owner_id,
                "Тест ITMO Test. Отправь /tasks, чтобы обновить и показать задания.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except SetupError as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        pass
    except HTTPError as exc:
        if exc.code == 409:
            sys.exit("Конфликт подключений. Проверь, не запущен ли этот бот в другом окне или на сервере.")
        sys.exit(f"Ошибка Bot API (HTTP {exc.code}).")
    except Exception as exc:
        sys.exit(f"Ошибка подключения: {type(exc).__name__}. Проверь доступ к Telegram.")
