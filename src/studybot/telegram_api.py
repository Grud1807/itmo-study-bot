import asyncio
import json
import mimetypes
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional


class TelegramAPI:
    def __init__(self, token: str):
        self.base = "https://api.telegram.org/bot{}/".format(token)

    async def call(self, method: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return await asyncio.to_thread(self._call_sync, method, payload or {})

    def _call_sync(self, method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.base + method,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=70) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not data.get("ok"):
            raise RuntimeError("Telegram API error: {}".format(data))
        return data

    async def send_message(self, chat_id: int, text: str, reply_markup: Optional[dict] = None) -> None:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        await self.call("sendMessage", payload)

    async def send_attachment(self, chat_id: int, kind: str, file_id: str = "",
                              local_path: str = "", caption: str = "") -> None:
        method, field = {
            "photo": ("sendPhoto", "photo"),
            "video": ("sendVideo", "video"),
            "audio": ("sendAudio", "audio"),
            "animation": ("sendAnimation", "animation"),
        }.get(kind, ("sendDocument", "document"))
        if local_path:
            await asyncio.to_thread(self._upload_sync, "sendDocument", "document", chat_id,
                                    Path(local_path), caption)
        elif file_id:
            await self.call(method, {"chat_id": chat_id, field: file_id,
                                     "caption": caption[:1024]})

    async def send_cover(self, chat_id, caption, keyboard):
        path = Path(__file__).parent / "assets" / "itmo.png"
        result = await asyncio.to_thread(self._upload_sync, "sendPhoto", "photo", chat_id,
                                         path, caption, keyboard)
        return result["message_id"]

    def _upload_sync(self, method: str, field: str, chat_id: int,
                     path: Path, caption: str, keyboard=None) -> dict:
        boundary = "StudyBot" + uuid.uuid4().hex
        parts = []
        fields = {"chat_id": str(chat_id), "caption": caption[:1024]}
        if keyboard:
            fields.update(parse_mode="HTML", reply_markup=json.dumps(keyboard))
        for key, value in fields.items():
            parts.append(("--{}\r\nContent-Disposition: form-data; name=\"{}\"\r\n\r\n{}\r\n".format(
                boundary, key, value)).encode("utf-8"))
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        parts.append(("--{}\r\nContent-Disposition: form-data; name=\"{}\"; filename=\"{}\"\r\n"
                      "Content-Type: {}\r\n\r\n".format(boundary, field, path.name.replace('"', ""), content_type)).encode("utf-8"))
        parts.append(path.read_bytes())
        parts.append(("\r\n--{}--\r\n".format(boundary)).encode("utf-8"))
        req = urllib.request.Request(
            self.base + method,
            data=b"".join(parts),
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=90) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not data.get("ok"):
            raise RuntimeError("Telegram media upload failed: {}".format(data))

        return data["result"]

    async def answer_callback(self, callback_id: str, text: str = "") -> None:
        await self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    async def updates(self, offset: int) -> List[dict]:
        result = await self.call(
            "getUpdates",
            {
                "offset": offset,
                "timeout": 15,
                "allowed_updates": ["message", "channel_post", "callback_query"],
            },
        )
        return list(result.get("result", []))
