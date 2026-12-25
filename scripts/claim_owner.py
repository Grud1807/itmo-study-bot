#!/usr/bin/env python3
"""Claim the bot owner from the first private /start message."""

from __future__ import annotations

import asyncio
from pathlib import Path

from studybot.settings import Settings
from studybot.telegram_api import TelegramAPI


def set_env_value(key: str, value: str) -> None:
    path = Path(".env")
    lines = path.read_text(encoding="utf-8").splitlines()
    output = []
    replaced = False
    for line in lines:
        if line.startswith(key + "="):
            output.append(f"{key}={value}")
            replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(f"{key}={value}")
    path.write_text("\n".join(output) + "\n", encoding="utf-8")
    path.chmod(0o600)


async def main() -> None:
    settings = Settings.from_env()
    if not settings.bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing")
    api = TelegramAPI(settings.bot_token)
    offset = 0
    print("Waiting for a private /start message...")
    while True:
        response = await api.call("getUpdates", {"offset": offset, "timeout": 50})
        for update in response.get("result", []):
            offset = max(offset, int(update["update_id"]) + 1)
            message = update.get("message", {})
            chat = message.get("chat", {})
            sender = message.get("from", {})
            if chat.get("type") != "private" or str(message.get("text", "")).split("@", 1)[0] != "/start":
                continue
            owner_id = int(sender.get("id", 0))
            if not owner_id:
                continue
            set_env_value("TELEGRAM_OWNER_ID", str(owner_id))
            await api.call(
                "sendMessage",
                {
                    "chat_id": owner_id,
                    "text": "✅ Бот привязан к твоему аккаунту. Продолжаю настройку…",
                },
            )
            print("Owner saved.")
            return


if __name__ == "__main__":
    asyncio.run(main())
