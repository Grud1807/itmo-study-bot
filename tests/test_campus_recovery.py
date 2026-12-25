import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from studybot import campus


def client():
    return SimpleNamespace(is_connected=lambda: True, disconnect=AsyncMock())


def test_stale_sender_cancelled_and_replaced(monkeypatch):
    async def exercise():
        old, fresh = client(), client()
        bot = SimpleNamespace(client=old, settings=None, db=None)
        cache = {}
        cancelled = asyncio.Event()

        async def sync(conn, settings, db, state, full):
            assert state is cache
            if conn is old:
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()
            else:
                assert conn is fresh

        monkeypatch.setattr(campus, "SYNC_TIMEOUT", 0.02)
        monkeypatch.setattr(campus, "sync", sync)
        monkeypatch.setattr(campus, "user_client", lambda settings: fresh)
        assert not await campus.sync_cycle(bot, cache, False)
        assert cancelled.is_set()
        old.disconnect.assert_awaited_once()
        assert await campus.sync_cycle(bot, cache, False)
        fresh.disconnect.assert_not_awaited()
    asyncio.run(exercise())


def test_failed_read_still_delivers_and_retries_full_history(monkeypatch):
    async def exercise():
        bot = SimpleNamespace(refresh_event=asyncio.Event(), deliver=AsyncMock(), panel=AsyncMock())
        attempts = []
        async def cycle(bot, cache, full):
            attempts.append(full)
            if len(attempts) == 1:
                bot.refresh_event.set()
                return False
            return True

        ready = asyncio.Event()
        bot.panel.side_effect = ready.set
        monkeypatch.setattr(campus, "sync_cycle", cycle)
        task = asyncio.create_task(campus.watch(bot, {}))
        await asyncio.wait_for(ready.wait(), 1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert attempts == [True, True]
        assert bot.deliver.await_count == 2
    asyncio.run(exercise())


def test_connection_error_does_not_reuse_dead_client(monkeypatch):
    old, fresh = client(), client()
    bot = SimpleNamespace(client=old, settings=None, db=None)
    monkeypatch.setattr(campus, "sync", AsyncMock(side_effect=ConnectionError()))
    monkeypatch.setattr(campus, "user_client", Mock(return_value=fresh))
    assert not asyncio.run(campus.sync_cycle(bot, {}, True))
    old.disconnect.assert_awaited_once()
    assert bot.client is fresh
