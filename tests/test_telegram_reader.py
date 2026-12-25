from datetime import datetime, timezone
from types import SimpleNamespace as Obj
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from tempfile import TemporaryDirectory
from pathlib import Path

from telethon import types
from studybot.db import Database
from studybot.sources import telegram_folder as tg
from studybot.bot import StudyBot
from studybot.telegram_api import TelegramAPI

NOW = datetime(2026, 12, 13, 9, tzinfo=timezone.utc)


class ReaderTest(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "tasks.sqlite3")
        self.db.initialize()
        self.settings = Obj(owner_id=42, telegram_folder_name="ИТМО",
                            telegram_api_id=1, telegram_api_hash="fake")
        self.group = types.Chat(12, "ITMO Test", types.ChatPhotoEmpty(), 2, NOW, 1)
        self.folder = Obj(id=5, title=types.TextWithEntities("ITMO🤟", []),
                          pinned_peers=[types.InputPeerChat(12)],
                          include_peers=[types.InputPeerChat(12), types.InputPeerChat(13)],
                          exclude_peers=[types.InputPeerChat(13)])
        self.client = AsyncMock(return_value=Obj(filters=[self.folder]))
        self.client.get_me.return_value = Obj(id=42, bot=False)
        self.client.get_entity.return_value = [self.group]

    async def test_group_only_and_restart(self):
        folder, chat, group = await tg.resolve_test_group(self.client, self.settings)
        self.assertEqual((folder, chat), (5, -12))
        self.client.get_entity.assert_awaited_once_with([types.InputPeerChat(12)])
        self.client.get_messages.return_value = [Obj(id=90)]
        await tg.read_new(self.client, self.db, chat, group)
        self.assertEqual(self.db.active_tasks(), [])
        self.db.update_source_state(tg.BINDING, "5:-12")
        self.folder.title = "Новое название"

        async def messages(entity, min_id, reverse):
            self.assertTrue(reverse)
            self.assertIs(entity, group)
            for i, text in enumerate(["Привет", "ДЗ по Python: сдать лабораторную завтра в 18:00",
                                      "ДЗ без срока"], 91):
                if i > min_id:
                    yield Obj(id=i, date=NOW, message=text)
        self.client.iter_messages = messages
        with patch.object(tg, "user_client", return_value=self.client):
            self.assertEqual(await tg.sync_telegram_folder(self.settings, self.db), 2)
            self.assertEqual(await tg.sync_telegram_folder(self.settings, Database(self.db.path)), 0)
        tasks = self.db.active_tasks()
        self.assertEqual(len(tasks), 2)
        self.assertIsNone(tasks[1].due_at)
        self.assertEqual(tasks[0].due_at, datetime(2026, 12, 14, 15, tzinfo=timezone.utc))
        api = AsyncMock(spec=TelegramAPI)
        bot = StudyBot(api, self.db, 42, "Europe/Moscow")
        await bot.command("/tasks")
        self.assertIn("14.12 в 18:00", api.send_message.await_args_list[1].args[1])
        self.client.download_media.assert_not_called()

    async def test_unknown_owner_or_removed_group(self):
        self.client.get_me.return_value.id = 99
        with self.assertRaises(tg.SetupError):
            await tg.resolve_test_group(self.client, self.settings)
        self.client.get_me.return_value.id = 42
        self.folder.exclude_peers.append(types.InputPeerChat(12))
        with self.assertRaises(tg.SetupError):
            await tg.resolve_test_group(self.client, self.settings, "5:-12")
        self.client.get_entity.assert_not_called()

    async def test_ambiguous_folder(self):
        self.client.return_value.filters.append(Obj(id=7, title="ИТМО"))
        with self.assertRaises(tg.SetupError):
            await tg.resolve_test_group(self.client, self.settings)

    async def test_unapproved_bot_group(self):
        bot = StudyBot(AsyncMock(), self.db, 42, "Europe/Moscow")
        await bot.handle({"message": {"chat": {"type": "group", "id": -99},
                                      "text": "ДЗ сдать завтра", "message_id": 1}})
        self.assertEqual(self.db.active_tasks(), [])

    def test_dates(self):
        for text, expected in [("Сдать до 15.12 в 18:00", "15 18:00"),
                               ("Лаба к 27.12", "27 23:59"),
                               ("Сдать послезавтра", "15 23:59")]:
            self.assertEqual(tg.infer_due_at(text, NOW).astimezone(tg.MOSCOW).strftime("%d %H:%M"), expected)

    async def test_local_launcher_and_tasks(self):
        import asyncio
        import runpy
        from unittest.mock import patch
        module = runpy.run_path("scripts/authorize_telegram.py")
        self.settings.telegram_session_path = str(self.db.path.parent / "fake")
        self.settings.bot_token = "fake"
        self.client.get_messages.return_value = [Obj(id=5)]
        with patch.dict(module["setup"].__globals__, user_client=lambda _: self.client), \
                patch("builtins.input", return_value="да"):
            await module["setup"](self.settings, self.db)
        self.assertEqual(self.db.source_cursor(tg.BINDING), "5:-12")
        api = AsyncMock(spec=TelegramAPI)
        bot = StudyBot(api, self.db, 42, "Europe/Moscow")
        api.updates.side_effect = [[{"update_id": i, "message": {
            "chat": {"type": "private"}, "from": {"id": user}, "text": "/tasks"}}
            for i, user in enumerate([99, 42])], asyncio.CancelledError()]
        async def messages(group, min_id, reverse):
            yield Obj(id=6, date=NOW, message="ДЗ по Python: сдать лабораторную завтра в 18:00")
        self.client.iter_messages = messages
        with patch.dict(module["run_test"].__globals__, user_client=lambda _: self.client):
            with self.assertRaises(asyncio.CancelledError):
                await module["run_test"](bot, self.settings, self.db)
        await module["notify_new"](bot, Database(self.db.path), -12)
        self.assertIn("Новое задание", api.send_message.await_args_list[0].args[1])
        self.assertEqual(api.send_message.await_count, 3)
        self.assertEqual(api.send_message.await_args.args[0], 42)
        self.assertIn("14.12 в 18:00", api.send_message.await_args.args[1])
