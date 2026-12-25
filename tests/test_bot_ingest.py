import tempfile
import unittest
from pathlib import Path

from studybot.bot import StudyBot
from studybot.db import Database


class FakeAPI:
    def __init__(self):
        self.messages = []
        self.attachments = []

    async def send_message(self, chat_id, text, reply_markup=None):
        self.messages.append((chat_id, text, reply_markup))

    async def send_attachment(self, chat_id, kind, file_id="", local_path="", caption=""):
        self.attachments.append((chat_id, kind, file_id, local_path, caption))


class BotIngestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.sqlite3")
        self.db.initialize()
        self.api = FakeAPI()
        self.bot = StudyBot(self.api, self.db, owner_id=42, timezone_name="Europe/Moscow", allowed_group_ids=(-100555,))

    def tearDown(self):
        self.tmp.cleanup()

    async def test_forwarded_owner_message_is_added_even_without_keyword(self):
        await self.bot.handle(
            {
                "message": {
                    "message_id": 10,
                    "date": 1790164800,
                    "from": {"id": 42},
                    "chat": {"id": 42, "type": "private"},
                    "text": "Решить номера 1–5 к 27.09",
                    "forward_origin": {
                        "type": "channel",
                        "date": 1790164800,
                        "message_id": 77,
                        "chat": {"id": -100123, "title": "Алгебра"},
                    },
                }
            }
        )
        tasks = self.db.active_tasks()
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].subject, "Алгебра")
        self.assertEqual(tasks[0].source_id, "-100123:77")
        self.assertEqual(len(self.api.messages), 1)

    async def test_group_homework_message_is_added(self):
        await self.bot.handle(
            {
                "message": {
                    "message_id": 88,
                    "date": 1790164800,
                    "from": {"id": 900},
                    "chat": {"id": -100555, "type": "supergroup", "title": "Python"},
                    "text": "ДЗ: пройти тест до 27.09, одна попытка",
                }
            }
        )
        tasks = self.db.active_tasks()
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].subject, "Python")
        self.assertTrue(tasks[0].one_attempt)

    async def test_unrelated_group_message_is_ignored(self):
        await self.bot.handle(
            {
                "message": {
                    "message_id": 89,
                    "date": 1790164800,
                    "from": {"id": 900},
                    "chat": {"id": -100555, "type": "supergroup", "title": "Python"},
                    "text": "Всем привет!",
                }
            }
        )
        self.assertEqual(self.db.active_tasks(), [])
        self.assertEqual(self.api.messages, [])

    async def test_group_assignment_keeps_source_link_and_delivers_file(self):
        await self.bot.handle({"message": {
            "message_id": 91, "date": 1790164800, "from": {"id": 900},
            "chat": {"id": -100555, "type": "supergroup", "title": "Python СУиР"},
            "message_thread_id": 21,
            "caption": "Лабораторная 2: изучить списки, выполнить задания и отправить в Futoke",
            "document": {"file_id": "file-1", "file_name": "lab2.pdf"},
        }})
        task = self.db.active_tasks()[0]
        self.assertEqual(task.url, "https://t.me/c/555/91?thread=21")
        self.assertEqual(task.source_url, "https://t.me/c/555/1")
        self.assertEqual(self.api.attachments[0][2], "file-1")
        self.assertIn("Исходное сообщение", self.api.messages[0][1])
        self.assertIn("изучить списки", self.api.messages[0][1])
        self.assertEqual(self.api.messages[0][2]["inline_keyboard"][1][0]["callback_data"],
                         "files:{}".format(task.id))

    async def test_groups_command_shows_known_chat_link(self):
        self.db.remember_chat("Python СУиР", "https://t.me/c/555/1")
        await self.bot.command("/groups")
        self.assertIn("https://t.me/c/555/1", self.api.messages[-1][1])
        self.assertIn("Python СУиР", self.api.messages[-1][1])

    async def test_file_button_resends_attachment(self):
        from studybot.domain import TaskDraft
        task_id = self.db.upsert(TaskDraft("telegram", "-100555:91", "Лабораторная"))
        self.db.add_attachment(task_id, "-100555:91", "document", file_id="file-1")
        async def answer_callback(*args):
            pass
        self.api.answer_callback = answer_callback
        await self.bot.callback({"id": "cb", "data": "files:{}".format(task_id)})
        self.assertEqual(len(self.api.attachments), 1)

    async def test_forwarded_album_files_stay_on_one_task(self):
        shared = {"date": 1790164800, "from": {"id": 42},
                  "chat": {"id": 42, "type": "private"}, "media_group_id": "album-7",
                  "forward_origin": {"type": "channel", "date": 1790164800,
                                     "chat": {"id": -100123, "title": "Python СУиР"}}}
        await self.bot.handle({"message": dict(shared, message_id=20,
                                                 caption="Лабораторная: выполнить задания",
                                                 document={"file_id": "file-a"})})
        await self.bot.handle({"message": dict(shared, message_id=21,
                                                 document={"file_id": "file-b"})})
        self.assertEqual(len(self.db.active_tasks()), 1)
        task = self.db.active_tasks()[0]
        self.assertEqual(len(self.db.attachments(task.id)), 2)
        self.assertEqual([x[2] for x in self.api.attachments], ["file-a", "file-b"])

    async def test_natural_python_lab_query_filters_subject(self):
        from studybot.domain import TaskDraft
        self.db.upsert(TaskDraft("telegram", "1", "Лабораторная 2", subject="Программирование на Python"))
        self.db.upsert(TaskDraft("telegram", "2", "Лабораторная 1", subject="Дискретная математика"))
        await self.bot.natural_query("Есть ли лаба по питону?")
        self.assertEqual(len(self.api.messages), 2)
        self.assertIn("Лабораторная 2", self.api.messages[-1][1])


if __name__ == "__main__":
    unittest.main()
