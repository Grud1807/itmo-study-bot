import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from .bot import StudyBot
from .db import Database
from .settings import Settings
from .sources.ical import fetch_ical
from .sources.telegram_folder import sync_telegram_folder
from .telegram_api import TelegramAPI


LOGGER = logging.getLogger(__name__)


async def sync_sources(settings: Settings, db: Database, bot: StudyBot = None) -> None:
    calendars = (
        ("lms", settings.lms_ical_url),
        ("futoke", settings.futoke_ical_url),
    )
    for source_name, calendar_url in calendars:
        if not calendar_url:
            continue
        try:
            for draft in await asyncio.to_thread(fetch_ical, calendar_url, source_name):
                db.upsert(draft)
            db.update_source_state(source_name)
        except Exception as exc:
            LOGGER.exception("%s sync failed", source_name)
            db.update_source_state(source_name, error=str(exc))

    try:
        await sync_telegram_folder(settings, db, bot.api if bot else None)
    except Exception as exc:
        LOGGER.warning("Telegram folder sync skipped: %s", exc)
        db.update_source_state("telegram_folder", error=str(exc))


async def source_loop(settings: Settings, db: Database, bot: StudyBot) -> None:
    while True:
        await sync_sources(settings, db, bot)
        try:
            await asyncio.wait_for(bot.refresh_event.wait(), timeout=15 * 60)
            bot.refresh_event.clear()
        except asyncio.TimeoutError:
            pass


async def digest_loop(settings: Settings, bot: StudyBot) -> None:
    hour, minute = [int(x) for x in settings.digest_time.split(":", 1)]
    tz = ZoneInfo(settings.timezone)
    last_sent = None
    while True:
        local = datetime.now(tz)
        if local.hour == hour and local.minute == minute and last_sent != local.date():
            await bot.command("/today")
            last_sent = local.date()
        await asyncio.sleep(20)


async def async_main() -> None:
    settings = Settings.from_env()
    if not settings.bot_token or not settings.owner_id:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_OWNER_ID in .env")
    db = Database(settings.database_path)
    db.initialize()
    api = TelegramAPI(settings.bot_token)
    bot = StudyBot(api, db, settings.owner_id, settings.timezone)
    await api.call(
        "setMyCommands",
        {
            "commands": [
                {"command": "today", "description": "План на сегодня"},
                {"command": "urgent", "description": "Срочное и просроченное"},
                {"command": "tasks", "description": "Все активные задачи"},
                {"command": "week", "description": "План на 7 дней"},
                {"command": "schedule", "description": "Пары на сегодня и завтра"},
                {"command": "groups", "description": "Где смотреть домашние задания"},
                {"command": "labs", "description": "Назначенные лабораторные"},
                {"command": "topics", "description": "Что изучить и повторить"},
                {"command": "deadlines", "description": "Дедлайны"},
                {"command": "refresh", "description": "Обновить источники"},
            ]
        },
    )
    await asyncio.gather(bot.run(), source_loop(settings, db, bot), digest_loop(settings, bot))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
