import asyncio
import fcntl
import os
import sys
from pathlib import Path
from datetime import datetime, timezone

from .courses import initialize, sync
from .settings import Settings
from .sources.telegram_folder import user_client
from .db import Database
from .telegram_api import TelegramAPI
from .course_ui import MENU, CourseBot
# Именно с него запускается текущая версия бота для учебных чатов

# A disconnected Telethon sender can leave a request waiting indefinitely.
SYNC_TIMEOUT = 180


async def read_groups(client, settings, db, cache, full):
    if not client.is_connected():
        await client.connect()
    await sync(client, settings, db, cache, full)


async def sync_cycle(bot, cache, full):
    try:
        await asyncio.wait_for(
            read_groups(bot.client, bot.settings, bot.db, cache, full),
            timeout=SYNC_TIMEOUT,
        )
    except (OSError, asyncio.TimeoutError) as error:
        print("Потеряна связь с группами", type(error).__name__, flush=True)
        # Rebuild the sender, not just its TCP connection. Do not start a
        # second client if teardown fails. Cron will relaunch this process.
        await asyncio.wait_for(bot.client.disconnect(), timeout=15)
        bot.client = user_client(bot.settings)
        return False
    except Exception as error:
        print("Ошибка обновления", type(error).__name__, flush=True)
        return False
    print("Синхронизация завершена", datetime.now(timezone.utc).isoformat(), flush=True)
    return True


async def watch(bot, cache):
    loop = asyncio.get_running_loop()
    checked = None
    while True:
        requested = bot.refresh_event.is_set()
        bot.refresh_event.clear()
        full = requested or checked is None or loop.time() - checked >= 900
        success = await sync_cycle(bot, cache, full)
        first = checked is None and success
        if success and full:
            checked = loop.time()
        # A previous attempt may have stored cards before losing the connection.
        try:
            await bot.deliver()
            if requested and not success:
                await bot.api.send_message(bot.owner_id, "Обновление неполное. Повторю автоматически.")
            elif requested or first:
                await bot.panel()
        except Exception as error:
            print("Ошибка отправки", type(error).__name__, flush=True)
        try:
            await asyncio.wait_for(bot.refresh_event.wait(), timeout=120 if success else 30)
        except asyncio.TimeoutError:
            pass


async def start_menu(bot):
    try:
        await bot.api.call("setMyCommands", {"commands": [
            {"command": key, "description": value} for key, value in MENU.items()]})
        print("Команды готовы")
    except Exception as error:
        print("Меню временно недоступно", type(error).__name__)


async def main():
    os.umask(0o077)
    settings = Settings.from_env()
    db = Database(Path("data/courses.sqlite3"))
    db.path.parent.mkdir(parents=True, exist_ok=True)
    lock = Path("data/itmo-test.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("Бот уже работает. Открой /help в Telegram.")
    initialize(db)
    bot = CourseBot(TelegramAPI(settings.bot_token), db, settings.owner_id, settings.timezone)
    bot.client, bot.settings = user_client(settings), settings
    try:
        if "--import" in sys.argv:
            await asyncio.wait_for(read_groups(bot.client, settings, db, {}, True), SYNC_TIMEOUT)
            return
        print("Бот запущен")
        await asyncio.gather(bot.run(), watch(bot, {}), start_menu(bot))
    finally:
        await asyncio.wait_for(bot.client.disconnect(), timeout=15)


if __name__ == "__main__":
    asyncio.run(main())