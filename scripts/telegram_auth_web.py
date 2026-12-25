#!/usr/bin/env python3
"""One-time Telegram authorization through a localhost-only web page."""

from __future__ import annotations

import asyncio
import html
import os
import secrets
import threading
from concurrent.futures import TimeoutError as FutureTimeout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.tl.functions.messages import GetDialogFiltersRequest


ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
HOST = "127.0.0.1"
PORT = 8766
CSRF_TOKEN = secrets.token_urlsafe(24)


def read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if raw.strip() and not raw.lstrip().startswith("#") and "=" in raw:
            key, value = raw.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def set_env(key: str, value: str) -> None:
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines()
    output: list[str] = []
    replaced = False
    for line in lines:
        if line.startswith(key + "="):
            output.append(f"{key}={value}")
            replaced = True
        else:
            output.append(line)
    if not replaced:
        output.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(output) + "\n", encoding="utf-8")
    ENV_PATH.chmod(0o600)


class TelegramAuth:
    def __init__(self) -> None:
        values = read_env()
        api_id = int(values.get("TELEGRAM_API_ID", "0") or 0)
        api_hash = values.get("TELEGRAM_API_HASH", "")
        if not api_id or not api_hash:
            raise SystemExit("First save TELEGRAM_API_ID and TELEGRAM_API_HASH at http://127.0.0.1:8765")
        session = values.get("TELEGRAM_SESSION_PATH", "./data/itmo_telegram")
        session_path = (ROOT / session).resolve() if not Path(session).is_absolute() else Path(session)
        session_path.parent.mkdir(parents=True, exist_ok=True)
        self.folder_name = values.get("TELEGRAM_FOLDER_NAME", "ИТМО")
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.client = TelegramClient(str(session_path), api_id, api_hash, loop=self.loop)
        self.phone = ""
        self.phone_code_hash = ""

    def run(self, coroutine):
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        try:
            return future.result(timeout=45)
        except FutureTimeout as exc:
            future.cancel()
            raise RuntimeError("Telegram did not answer in time") from exc

    async def _connect(self) -> None:
        if not self.client.is_connected():
            await self.client.connect()

    async def _send_code(self, phone: str) -> None:
        await self._connect()
        result = await self.client.send_code_request(phone)
        self.phone = phone
        self.phone_code_hash = result.phone_code_hash

    def send_code(self, phone: str) -> None:
        self.run(self._send_code(phone))

    async def _sign_in(self, code: str) -> str:
        await self._connect()
        try:
            await self.client.sign_in(self.phone, code=code, phone_code_hash=self.phone_code_hash)
        except SessionPasswordNeededError:
            return "password"
        return await self._finish()

    def sign_in(self, code: str) -> str:
        return str(self.run(self._sign_in(code)))

    async def _sign_in_password(self, password: str) -> str:
        await self._connect()
        await self.client.sign_in(password=password)
        return await self._finish()

    def sign_in_password(self, password: str) -> str:
        return str(self.run(self._sign_in_password(password)))

    async def _finish(self) -> str:
        me = await self.client.get_me()
        filters = await self.client(GetDialogFiltersRequest())
        names = []
        for item in getattr(filters, "filters", filters):
            title = getattr(item, "title", "")
            names.append(getattr(title, "text", str(title)))
        set_env("TELEGRAM_OWNER_ID", str(me.id))
        return "done" if self.folder_name in names else "folder_missing"


AUTH = TelegramAuth()


def layout(content: str) -> bytes:
    markup = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Telegram — авторизация</title><style>
:root {{ color-scheme:dark; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif }} body {{ margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1020;color:#eef2ff }}
main {{ width:min(560px,calc(100% - 32px));padding:28px;background:#151b30;border:1px solid #2c365c;border-radius:22px;box-sizing:border-box;box-shadow:0 24px 70px #0008 }}
h1 {{ margin:0 0 8px }} p {{ color:#aeb9dc;line-height:1.5 }} label {{ display:block;margin:18px 0 7px;font-weight:700 }}
input {{ width:100%;box-sizing:border-box;padding:13px;border:1px solid #39466f;border-radius:12px;background:#0d1326;color:#fff;font-size:17px }}
button {{ width:100%;margin-top:20px;padding:14px;border:0;border-radius:12px;background:#6d5dfc;color:#fff;font-weight:750;font-size:16px }}
.ok {{ padding:14px;background:#173b2c;color:#8ef0b8;border-radius:12px }} .bad {{ padding:14px;background:#421f2b;color:#ffafc5;border-radius:12px }}
</style></head><body><main><h1>🔐 Telegram-доступ</h1>{content}</main></body></html>"""
    return markup.encode("utf-8")


def form(action: str, field: str, label: str, field_type: str, intro: str, button: str) -> bytes:
    return layout(
        f"<p>{html.escape(intro)}</p><form method='post' action='{action}'>"
        f"<input type='hidden' name='csrf' value='{CSRF_TOKEN}'>"
        f"<label>{html.escape(label)}</label><input name='{field}' type='{field_type}' required autocomplete='off'>"
        f"<button>{html.escape(button)}</button></form>"
    )


class Handler(BaseHTTPRequestHandler):
    def send_html(self, body: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/":
            self.send_html(layout("<div class='bad'>Страница не найдена</div>"), 404)
            return
        self.send_html(form("/send-code", "phone", "Телефон", "tel", "Введи номер Telegram в формате +7… Telegram пришлёт код в официальное приложение.", "Получить код"))

    def do_POST(self) -> None:  # noqa: N802
        length = min(int(self.headers.get("Content-Length", "0")), 8_192)
        data = parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
        if data.get("csrf", [""])[0] != CSRF_TOKEN:
            self.send_html(layout("<div class='bad'>Сессия устарела. Обнови страницу.</div>"), 403)
            return
        try:
            if self.path == "/send-code":
                AUTH.send_code(data.get("phone", [""])[0].strip())
                self.send_html(form("/sign-in", "code", "Код из Telegram", "password", "Код не логируется и передаётся только Telegram.", "Войти"))
            elif self.path == "/sign-in":
                result = AUTH.sign_in(data.get("code", [""])[0].strip())
                if result == "password":
                    self.send_html(form("/password", "password", "Пароль 2FA", "password", "На аккаунте включена двухэтапная защита.", "Подтвердить"))
                else:
                    self.finish_page(result)
            elif self.path == "/password":
                self.finish_page(AUTH.sign_in_password(data.get("password", [""])[0]))
            else:
                self.send_html(layout("<div class='bad'>Неизвествен шаг</div>"), 404)
        except Exception as exc:
            self.send_html(layout(f"<div class='bad'>Telegram ответил: {html.escape(type(exc).__name__)}</div><p>Можно вернуться назад и повторить.</p>"), 400)

    def finish_page(self, result: str) -> None:
        if result == "done":
            self.send_html(layout("<div class='ok'>✓ Telegram подключён. Папка «ИТМО» найдена.</div><p>Эту вкладку можно закрыть.</p>"))
        else:
            self.send_html(layout("<div class='bad'>Telegram подключён, но папка «ИТМО» не найдена.</div>"))

    def log_message(self, *_args: object) -> None:
        return


if __name__ == "__main__":
    print(f"Open http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
