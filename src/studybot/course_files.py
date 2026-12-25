"""Deliver only one explicitly requested, currently accessible attachment."""
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from .courses import belongs, resolve, file_info

LIMIT = 45 * 1024 * 1024


async def deliver_file(client, settings, db, api, row, index):
    files = json.loads(row["files"] or "[]")
    if not 0 <= index < len(files):
        return "Файл больше не связан с карточкой."
    ref = files[index]
    if ref["blocked"]:
        return "Пересылка запрещена. Открой исходное сообщение."
    selected = await resolve(client, settings, db)
    source = next((v for v in selected if v[0].subject == row["subject"]), None)
    if not source or str(source[2]) != row["origin"].split(":")[0]:
        return "Источник больше не подключён."
    _, group, cid, tid = source
    msg = await client.get_messages(group, ids=ref["id"])
    if not msg or msg.id != ref["id"] or msg.chat_id != cid or not belongs(msg, tid):
        return "Вложение недоступно."
    file = file_info(msg, group)
    if not file or file != ref or file["blocked"]:
        return "Вложение изменилось или защищено. Открой оригинал."
    if not 0 < file["size"] <= LIMIT:
        return "Файл больше 45 МБ или размер неизвестен. Открой оригинал."
    name = re.sub(r'[^\w .()+-]', '_', file["name"]).strip(". ")[:100] or "document"
    with TemporaryDirectory(prefix="itmo-") as folder:
        path = Path(folder) / name
        with path.open("wb") as output:
            async for chunk in client.iter_download(msg.media):
                if output.tell() + len(chunk) > LIMIT:
                    return "Файл больше 45 МБ."
                output.write(chunk)
        if path.stat().st_size != file["size"]:
            return "Файл загружен не полностью. Попробуй снова."
        await api.send_attachment(settings.owner_id, "document", local_path=str(path),
                                  caption=row["subject"])
    return None
