import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock
import pytest

from studybot.course_rules import classify
from studybot.course_ui import CourseBot, overview
from studybot.courses import initialize, scan
from studybot.db import Database
from studybot.source_catalog import SOURCES


@pytest.mark.parametrize("text, expected", [
    ("Можно ли перенести контрольную на вторник?", None),
    ("Вопросы к экзамену обновлены", "prep"),
    ("К контрольной повторите интегралы", "prep"),
    ("Консультации сегодня не будет", "news"),
    ("Тесты будут открыты с 21 по 27 декабря", "prep"),
    ("Задания делать не нужно соответственно", "news"),
    ("Лекцию по анализу переносим", "news"),
    ("Если тема из готовых, согласовывать не нужно", "news"),
    ("Хочу подробные примеры подготовить", None),
    ("Домашнее задание 2-3. Решаем на листочках", "task"),
    ("Кто сделал ДЗ?", None),
    ("/tasks", None)
])
def test_rules(text, expected):
    assert classify(text) == expected


def test_import(tmp_path):
    db = Database(tmp_path / "data.db")
    initialize(db)
    now = datetime.now(timezone.utc)
    def msg(i, topic, age):
        return Obj(id=i, message="ДЗ: решить задачи", date=now-timedelta(days=age), file=None,
                   reply_to=Obj(forum_topic=True, reply_to_top_id=topic, reply_to_msg_id=2))
    messages = [msg(3, 8, 0), msg(2, 7, 12), msg(1, 7, 15)]
    async def iterator(group, reply_to, min_id):
        assert reply_to == 7
        for m in messages:
            yield m
    async def run():
        api = AsyncMock()
        bot = CourseBot(api, db, 42, "Europe/Moscow")
        args = Obj(iter_messages=iterator), db, (SOURCES[0], Obj(), -100123, 7), now
        assert await scan(*args) == 1
        assert await scan(*args) == 0
        await bot.deliver()
        api.send_message.assert_not_called()
        messages.insert(0, msg(4, 7, 0))
        assert await scan(*args) == 1
        await bot.deliver()
        await bot.deliver()
        api.send_message.assert_awaited_once()
        assert len(db.active_tasks()) == 2
        assert "/prep" in overview(db)
    asyncio.run(run())


def test_courses_callbacks_are_isolated(tmp_path):
    from studybot.course_ui import task_keyboard
    from studybot.domain import TaskDraft
    db = Database(tmp_path / "data.db")
    initialize(db)
    task = db.get_task(db.upsert(TaskDraft("telegram", "1:1", "ДЗ")))
    button = task_keyboard(task)["inline_keyboard"][0][0]["callback_data"]
    assert button == "course:done:1"
    async def check():
        bot = CourseBot(AsyncMock(), db, 42, "Europe/Moscow")
        for sender, data, expected in [(42, "done:1", "active"), (99, button, "active"), (42, button, "done")]:
            await bot.handle({"callback_query": {"id": "1", "from": {"id": sender}, "data": data}})
            assert db.get_task(task.id).status == expected
    asyncio.run(check())
