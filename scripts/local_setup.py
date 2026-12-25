#!/usr/bin/env python3
"""Local-only setup page for secrets that must never be pasted into chat."""

from __future__ import annotations

import html
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs


ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
HOST = "127.0.0.1"
PORT = 8765
CSRF_TOKEN = secrets.token_urlsafe(24)
ALLOWED_KEYS = (
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_API_ID",
    "TELEGRAM_API_HASH",
    "LMS_ICAL_URL",
    "FUTOKE_ICAL_URL",
)


def read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    if not ENV_PATH.exists():
        return values
    for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
        if not raw.strip() or raw.lstrip().startswith("#") or "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def write_env(updates: dict[str, str]) -> None:
    current = read_env()
    for key in ALLOWED_KEYS:
        value = updates.get(key, "").strip()
        if value:
            current[key] = value

    defaults = {
        "TELEGRAM_BOT_TOKEN": "",
        "TELEGRAM_OWNER_ID": current.get("TELEGRAM_OWNER_ID", ""),
        "DAILY_DIGEST_TIME": "08:00",
        "TIMEZONE": "Europe/Moscow",
        "DATABASE_PATH": "./data/studybot.sqlite3",
        "LMS_ICAL_URL": "",
        "FUTOKE_ICAL_URL": "",
        "TELEGRAM_API_ID": "",
        "TELEGRAM_API_HASH": "",
        "TELEGRAM_SESSION_PATH": "./data/itmo_telegram",
        "TELEGRAM_FOLDER_NAME": "ИТМО",
    }
    defaults.update(current)
    ordered = "\n".join(f"{key}={defaults[key]}" for key in defaults) + "\n"
    ENV_PATH.write_text(ordered, encoding="utf-8")
    ENV_PATH.chmod(0o600)


def page(message: str = "") -> bytes:
    values = read_env()
    fields = [
        ("TELEGRAM_BOT_TOKEN", "Токен бота из BotFather", "password"),
        ("TELEGRAM_API_ID", "Telegram API ID", "text"),
        ("TELEGRAM_API_HASH", "Telegram API Hash", "password"),
        ("LMS_ICAL_URL", "LMS iCal URL (можно позже)", "password"),
        ("FUTOKE_ICAL_URL", "Futoke iCal URL (можно позже)", "password"),
    ]
    rows = []
    for key, label, field_type in fields:
        saved = bool(values.get(key))
        placeholder = "уже сохранён — оставь пустым" if saved else ""
        badge = '<span class="ok">сохранён</span>' if saved else ""
        rows.append(
            f'<label>{html.escape(label)} {badge}'
            f'<input name="{key}" type="{field_type}" placeholder="{html.escape(placeholder)}" '
            'autocomplete="off" spellcheck="false"></label>'
        )
    notice = f'<div class="notice">{html.escape(message)}</div>' if message else ""
    markup = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>ITMO Study Planner — настройка</title>
<style>
:root {{ color-scheme: dark; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }}
body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:#0b1020; color:#eef2ff; }}
main {{ width:min(620px,calc(100% - 32px)); background:#151b30; border:1px solid #2c365c; border-radius:22px; padding:28px; box-sizing:border-box; box-shadow:0 24px 70px #0008; }}
h1 {{ margin:0 0 8px; font-size:28px; }} p {{ color:#aeb9dc; line-height:1.45; }}
label {{ display:block; margin:18px 0 6px; font-weight:650; }}
input {{ display:block; width:100%; box-sizing:border-box; margin-top:7px; border:1px solid #39466f; border-radius:12px; padding:13px; background:#0d1326; color:white; font-size:16px; }}
button {{ width:100%; border:0; border-radius:12px; padding:14px; margin-top:22px; background:#6d5dfc; color:white; font-size:16px; font-weight:750; cursor:pointer; }}
.ok {{ float:right; color:#65d69a; font-size:13px; }} .notice {{ padding:12px; border-radius:10px; background:#173b2c; color:#8ef0b8; }}
small {{ display:block; color:#7f8ab0; margin-top:16px; line-height:1.45; }}
</style></head><body><main><h1>🎓 ITMO Study Planner</h1>
<p>Локальная настройка. Данные записываются только в <code>.env</code> на этом Mac.</p>{notice}
<form method="post"><input type="hidden" name="csrf" value="{CSRF_TOKEN}">{''.join(rows)}
<button type="submit">Сохранить на Mac</button></form>
<small>Сервер слушает только 127.0.0.1:8765 и не доступен из интернета. Пустые поля не затирают уже сохранённые значения.</small>
</main></body></html>"""
    return markup.encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: bytes, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/":
            self._send(b"Not found", 404)
            return
        self._send(page())

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/":
            self._send(b"Not found", 404)
            return
        length = min(int(self.headers.get("Content-Length", "0")), 32_768)
        form = parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
        if form.get("csrf", [""])[0] != CSRF_TOKEN:
            self._send(page("Сессия устарела. Обнови страницу."), 403)
            return
        write_env({key: form.get(key, [""])[0] for key in ALLOWED_KEYS})
        self._send(page("✓ Данные сохранены. Эту вкладку можно закрыть."))

    def log_message(self, *_args: object) -> None:
        return


if __name__ == "__main__":
    print(f"Open http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
