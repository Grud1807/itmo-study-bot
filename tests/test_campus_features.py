import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

import pytest
from studybot.course_rules import course_date
from studybot.courses import initialize, scan
from studybot.course_ui import card, rows, CourseBot
from studybot.course_files import deliver_file
from studybot.db import Database
from studybot.source_catalog import SOURCES
from studybot.sources.telegram_folder import MOSCOW

NOW = datetime(2026, 12, 13, 9, tzinfo=timezone.utc)
CID = -100123
SOURCE = (SOURCES[0], Obj(), CID, 7)


@pytest.mark.parametrize("text,expected", [
    ("Ребята, в следующую пятницу контрольная", "18.12 23:59"),
    ("Тесты с 21 по 27 декабря", "27.12 23:59"),
    ("Дедлайн переносим с 15.12 на 17.12 в 16:30", "17.12 16:30"),
    ("Контрольная в среду в 10:30", "16.12 10:30"),
    ("ДЗ для группы 1.3", None), ("ДЗ до 32.12", None)])
def test_dates(text, expected):
    due, exact = course_date(text, NOW)
    assert (due.astimezone(MOSCOW).strftime("%d.%m %H:%M") if due else None) == expected


def message(i, text, sender=4, parent=7, file=False):
    return Obj(message=text, id=i, chat_id=CID, date=NOW, sender_id=sender, photo=None,
               reply_to=Obj(forum_topic=True, reply_to_top_id=7, reply_to_msg_id=parent),
               media=Obj(), document=file, file=Obj(name="Лист.pdf",size=3) if file else None)


def test_edits_and_delivery(tmp_path, monkeypatch):
    db = Database(tmp_path/"test.db")
    initialize(db)
    messages = [message(1, "ДЗ <1> до пятницы"), message(2, "",file=True)]
    async def iterator(*args, **kwargs):
        for m in reversed(messages):
            yield m
    client = Obj(iter_messages=iterator)
    cache = {}
    async def run():
        api = AsyncMock()
        bot = CourseBot(api, db, 42, "Europe/Moscow")
        await scan(client, db, SOURCE, NOW, cache)
        row, = rows(db,"task")
        text, kb = card(row, MOSCOW)
        assert "&lt;1&gt;" in text and "23:59" not in text
        assert kb["inline_keyboard"][2][0]["url"].endswith("/1?thread=7")
        assert json.loads(row["files"])[0]["id"] == 2
        messages.append(message(3, "Дедлайн перенесён на 21 декабря",parent=1))
        await scan(client, db, SOURCE, NOW, cache)
        row, = rows(db, "task")
        assert row["previous"] and row["correction"].endswith("/3?thread=7")
        assert db.active_tasks()[0].due_at.day == 21
        await bot.deliver()
        await scan(client, db, SOURCE, NOW, cache, True)
        await bot.deliver()
        api.send_message.assert_awaited_once()
        messages.append(message(4, "Переносим на 25 декабря",sender=10,parent=1))
        await scan(client, db, SOURCE, NOW, cache)
        assert db.active_tasks()[0].due_at.day == 21
        messages[0].message = "Контрольная завтра"
        messages[0].edit_date = NOW.replace(hour=12)
        await scan(client, db, SOURCE, NOW, cache, True)
        assert not db.active_tasks()
        assert len(rows(db, "prep")) == 1
        monkeypatch.setattr("studybot.course_files.resolve", AsyncMock(return_value=[SOURCE]))
        client.get_messages = AsyncMock(return_value=messages[1])
        async def download(media):
            yield b"pdf"
        client.iter_download = download
        settings = Obj(owner_id=42)
        async def send(owner, kind, local_path, caption):
            assert owner == 42 and Path(local_path).read_bytes() == b"pdf"
        api.send_attachment.side_effect = send
        assert await deliver_file(client, settings, db, api, row, 0) is None
        assert not Path(api.send_attachment.await_args.kwargs["local_path"]).exists()
        messages[1].noforwards = True
        assert await deliver_file(client, settings, db, api, row, 0)
        api.send_attachment.assert_awaited_once()
    asyncio.run(run())


def test_cancellation_and_uncertain_change(tmp_path):
    db = Database(tmp_path/"events.db")
    initialize(db)
    messages = [message(1,"ДЗ до пятницы"),message(2,"ДЗ до вторника"),
                message(3,"Дедлайн переносим на субботу")]
    async def iterator(*args,**kwargs):
        for m in reversed(messages):
            yield m
    async def run():
        cache = {}
        client = Obj(iter_messages=iterator)
        await scan(client, db, SOURCE, NOW, cache)
        assert len(rows(db, "news")) == 1
        assert {t.due_at.day for t in db.active_tasks()} == {15,18}
        messages.append(message(4,"Задание отменили",parent=1))
        await scan(client, db, SOURCE, NOW, cache)
        assert len(db.active_tasks()) == 1
        assert db.active_tasks()[0].due_at.day == 15
        bot = CourseBot(AsyncMock(),db,42,"Europe/Moscow")
        text, keyboard = bot.page("tasks",0)
        assert "ДЗ до вторника" in text
        data = keyboard["inline_keyboard"][0][0]["callback_data"]
        await bot.handle({"callback_query":{"id":"abc","from":{"id":42},"data":data,
                          "message":{"message_id":5,"chat":{"id":42}}}})
        method, payload = bot.api.call.await_args.args
        assert method == "editMessageText"
        assert "ДЗ до вторника" in payload["text"]
    asyncio.run(run())


def test_navigation_retry():
    from io import BytesIO
    from urllib.error import HTTPError
    async def run():
        api = AsyncMock()
        bot = CourseBot(api, None, 42, "Europe/Moscow")
        for body in [b"Bad Request: message is not modified", b"message to edit not found"]:
            api.call.side_effect = HTTPError("", 400, "", {}, BytesIO(body))
            await bot.show("Меню", {}, 5)
        api.send_message.assert_awaited_once()
    asyncio.run(run())


def test_overdue_restore_and_cover(tmp_path):
    from studybot.course_ui import overdue, overview
    from studybot.courses import save
    db = Database(tmp_path/"test.db")
    initialize(db)
    async def run():
        api = AsyncMock()
        api.send_cover.return_value = 101
        bot = CourseBot(api, db, 42, "Europe/Moscow")
        bot.now = lambda: NOW
        draft = dict(id=9, kind="task", title="ДЗ 9", due=NOW, precise=True,
                     date=NOW, correction=None, files=[])
        save(db, SOURCE, draft, "", True)
        row, = rows(db, "task")
        assert overdue(row, NOW)
        assert "ДЗ 9" not in bot.page("tasks",0)[0]
        assert "ДЗ 9" not in bot.page("today",0)[0]
        assert "ДЗ 9" in bot.page("overdue",0)[0]
        await bot.command("/help")
        await bot.command("/overdue")
        api.send_cover.assert_awaited_once()
        assert api.call.await_args.args[0] == "editMessageCaption"
        kb = card(row, MOSCOW, "overdue:0", NOW)[1]["inline_keyboard"]
        assert kb[2][0]["url"].endswith("/9?thread=7")
        async def click(data):
            await bot.handle({"callback_query":{"id":"cb","message":{"message_id":101},
                             "data":data,"from":{"id":42}}})
        await click(kb[0][0]["callback_data"])
        assert "ДЗ 9" in bot.page("tasks",0)[0]
        assert "ДЗ 9" not in bot.page("overdue",0)[0]
        assert not overdue(rows(Database(db.path),"task")[0], NOW)
        assert db.active_tasks()[0].due_at == NOW
        save(db, SOURCE, dict(draft, due=NOW.replace(hour=8)), "9", False)
        assert "ДЗ 9" in bot.page("overdue",0)[0]
        await click(kb[1][0]["callback_data"])
        assert not rows(db, "task")
        assert not db.active_tasks()
    asyncio.run(run())


def test_date_only_overdue_at_midnight():
    from studybot.course_ui import overdue
    row = dict(kind="task", event="2026-12-13T20:59:00+00:00", precise="0", restored_due="")
    assert not overdue(row, NOW.replace(hour=20, minute=59, second=59))
    assert overdue(row, NOW.replace(hour=21))
