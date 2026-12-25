import html
import json
import re
from datetime import datetime, timezone, timedelta
from urllib.error import HTTPError
from .bot import StudyBot
from .source_catalog import SOURCES
from .course_rules import LABELS
from .course_files import deliver_file
from .planner import today_plan
from .render import task_keyboard as original_keyboard

MENU = {"tasks": "Задания", "overdue": "Срок прошёл", "prep": "Контрольные и подготовка",
        "news": "Важные объявления", "materials": "Материалы",
        "groups": "Подключённые темы", "refresh": "Проверить обновления",
        "today": "План на сегодня", "help": "Главное меню"}
PAGES = {"tasks": "task", "overdue": "task", "prep": "prep", "news": "news", "materials": "material"}
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
DAYS = "пн вт ср чт пт сб вс".split()
SIZE = 5


def button(label, data):
    return {"text": label, "callback_data": "course:" + data}


def rows(db, kind=None, pending=False):
    with db.connect() as conn:
        return conn.execute("""SELECT c.rowid AS n, c.*, t.id AS task_id, t.status
          FROM course_items c LEFT JOIN tasks t ON t.source='telegram' AND t.source_id=c.origin
          WHERE (? IS NULL OR c.kind=?) AND (?=0 OR c.notified=0)
          AND c.kind!='withdrawn' AND (c.kind!='task' OR t.status='active')
          ORDER BY c.sent DESC""", (kind, kind, pending)).fetchall()


def short(text, size):
    return text if len(text) <= size else text[:size-1].rstrip()+"…"


def date_label(raw, tz, precise=False):
    d = datetime.fromisoformat(raw).astimezone(tz)
    return f"{DAYS[d.weekday()]}, {d.day} {MONTHS[d.month-1]}" + (d.strftime(" · %H:%M") if precise else "")


def overdue(row, now):
    if row["kind"] != "task" or not row["event"] or row["restored_due"] == row["event"]:
        return False
    due = datetime.fromisoformat(row["event"])
    if row["precise"] != "1":
        return now >= due + timedelta(minutes=1)
    return now >= due


def overview(db, now=None):
    now = now or datetime.now(timezone.utc)
    tasks = rows(db, "task")
    late = sum(overdue(r, now) for r in tasks)
    return ("<b>Моя учёба  ·  ИТМО</b>\n\n"
            f"В работе   <b>{len(tasks)-late}</b>      Срок прошёл   <b>{late}</b>\n"
            f"Подготовка   <b>{len(rows(db,'prep'))}</b>      Материалы   <b>{len(rows(db,'material'))}</b>\n"
            f"Объявления   <b>{len(rows(db,'news'))}</b>\n\n"
            "<i>Выбери раздел ниже. Быстрый переход к подготовке — /prep</i>")


def home():
    return {"inline_keyboard": [
        [button("Сегодня", "today:0"), button("В работе", "tasks:0")],
        [button("Срок прошёл", "overdue:0")],
        [button("Контрольные и подготовка", "prep:0")],
        [button("Объявления", "news:0"), button("Материалы", "materials:0")],
        [button("Источники", "groups"), button("↻ Обновить", "refresh")]]}


def task_keyboard(task):
    keyboard = original_keyboard(task)
    for row in keyboard["inline_keyboard"]:
        for b in row:
            if "callback_data" in b:
                b["callback_data"] = "course:" + b["callback_data"]
    return keyboard


def card(row, tz, back="help", now=None):
    late = overdue(row, now or datetime.now(timezone.utc))
    kind = row["kind"]
    label = {"task":"Задание", "prep":"Подготовка", "news":"Объявление", "material":"Материал"}[kind]
    if row["revision"] == "update":
        label = "Изменения  /  " + label
    lines = [f"<b>{html.escape(row['subject'])}</b>", label, ""]
    if row["event"]:
        when = date_label(row["event"], tz, row["precise"] == "1")
        prefix = "Сдать до" if kind == "task" else "Дата"
        if late:
            prefix = "Срок прошёл"
        elif kind == "task" and row["restored_due"] == row["event"]:
            prefix = "Возвращено в работу · срок был"
        if kind == "prep" and re.search(r"\bс\s+\d+.{0,18}\s+(?:по|до)\s+\d+", row["title"], re.I):
            prefix = "Доступно по"
        lines += [f"{prefix}   <b>{when}</b>"]
    elif kind == "task":
        lines.append("Срок не указан")
    if row["previous"]:
        lines.append("<s>Было  " + date_label(row["previous"], tz, not row["previous"].endswith("20:59:00+00:00")) + "</s>")
    if row["event"] or kind == "task":
        lines.append("")
    if row["correction"] and kind != "news":
        lines.append("<i>Исходное сообщение до переноса</i>")
    lines.append(html.escape(row["title"]))
    lines += ["", "<i>Опубликовано  " + date_label(row["sent"], tz, True) + "</i>"]
    controls = []
    if kind == "task":
        key = str(row["task_id"])
        if late:
            controls.append([button("↩ Вернуть в работу", "restore:"+key)])
            controls.append([button("✓ Выполнено", "done:"+key)])
        else:
            controls.append([button("✓ Выполнено", "done:"+key), button("На завтра", "tomorrow:"+key)])
    for i, file in enumerate(json.loads(row["files"] or "[]")):
        if not file["blocked"] and 0 < file["size"] <= 45*1024*1024:
            controls.append([button("↓ Получить  ·  "+short(file["name"], 32), f"file:{row['n']}:{i}")])
        else:
            lines.append("В источнике  ·  " + html.escape(short(file["name"], 48)))
    if row["correction"]:
        controls.append([{"text": "Уточнение ↗", "url": row["correction"]}])
    if row["url"]:
        controls.append([{"text":"К сообщению в группе ↗", "url":row["url"]}])
    controls.append([button("‹ Назад" if back != "help" else "Главное меню", back)])
    return "\n".join(lines), {"inline_keyboard": controls}


class CourseBot(StudyBot):
    client = settings = None

    def page(self, name, page):
        items = rows(self.db, PAGES.get(name, "task"))
        if name in ("tasks", "today", "overdue"):
            now = self.now()
            items = [r for r in items if overdue(r, now) == (name == "overdue")]
        if name == "today":
            by_id = {r["task_id"]:r for r in items}
            items = [by_id[i.task.id] for i in today_plan([t for t in self.db.active_tasks() if t.id in by_id], self.now())
                     if i.task.id in by_id]
        elif name == "overdue":
            items.sort(key=lambda r: r["event"], reverse=True)
        elif name in ("tasks", "prep"):
            now = self.now().isoformat()
            items.sort(key=lambda r: (not r["event"], name == "prep" and r["event"] < now, r["event"]))
        total = max(1, (len(items)+SIZE-1)//SIZE)
        page = max(0, min(page, total-1))
        lines = [f"<b>{MENU[name]}</b>    {page+1} / {total}"]
        buttons = []
        for i, r in enumerate(items[page*SIZE:(page+1)*SIZE], 1):
            subject = html.escape(r["subject"])
            stamp = date_label(r["event"], self.tz, r["precise"]=="1") if r["event"] else (
                "без срока" if r["kind"]=="task" else date_label(r["sent"], self.tz))
            if r["restored_due"] and r["restored_due"] == r["event"]:
                stamp = "Возвращено · " + stamp
            lines.append(f"<b>{i}   {subject}</b>\n{html.escape(short(r['title'], 70))}\n<i>{stamp}</i>")
            buttons.append(button(str(i), f"open:{r['n']}:{name}:{page}"))
        if buttons:
            lines.append("Выбери номер, чтобы открыть карточку.")
        else:
            lines.append("Пока здесь пусто.")
        nav = []
        if page:
            nav.append(button("‹ Назад", f"{name}:{page-1}"))
        nav.append(button("Меню", "help"))
        if page+1 < total:
            nav.append(button("Далее ›", f"{name}:{page+1}"))
        return "\n\n".join(lines), {"inline_keyboard": ([buttons] if buttons else [])+[nav]}

    def panel_id(self):
        return int(self.db.source_cursor("panel_photo") or 0) if self.db else 0

    async def panel(self):
        await self.display("help", self.panel_id())

    async def show(self, text, keyboard, message_id=None):
        # A zero ID requests a new panel. None is a standalone notification.
        if message_id is not None and message_id == self.panel_id():
            if message_id:
                try:
                    await self.api.call("editMessageCaption", {
                        "chat_id": self.owner_id, "message_id": message_id, "caption": text,
                        "parse_mode": "HTML", "reply_markup": keyboard})
                    return
                except HTTPError as exc:
                    if exc.code != 400:
                        raise
                    reason = exc.read().lower()
                    if b"message is not modified" in reason:
                        return
                    if b"message to edit not found" not in reason and b"can't be edited" not in reason:
                        raise
            new_id = await self.api.send_cover(self.owner_id, text, keyboard)
            self.db.update_source_state("panel_photo", str(new_id))
            return
        if message_id:
            try:
                await self.api.call("editMessageText", {
                    "chat_id": self.owner_id, "message_id": message_id, "text": text,
                    "parse_mode": "HTML", "reply_markup": keyboard, "disable_web_page_preview": True})
                return
            except HTTPError as exc:
                if exc.code != 400:
                    raise
                if b"message is not modified" in exc.read().lower():
                    return
                # An old message can be unavailable for editing. Send a fresh card.
        await self.api.send_message(self.owner_id, text, keyboard)

    async def display(self, data, mid=None):
        name, *args = data.split(":")
        if name in PAGES or name == "today":
            await self.show(*self.page(name, int(args[0]) if args else 0), mid)
        elif name == "groups":
            text = "\n\n".join(html.escape(s.chat + (" → "+s.topic if s.topic else "")) for s in SOURCES)
            await self.show("<b>Источники</b>\n\n"+text, {"inline_keyboard":[[button("Меню","help")]]}, mid)
        elif name in ("file","open"):
            row = next((r for r in rows(self.db) if r["n"] == int(args[0])), None)
            if not row:
                await self.show("Карточка больше не активна.", home(), mid)
            elif name == "open":
                await self.show(*card(row, self.tz, ":".join(args[1:]), self.now()), mid)
            else:
                try:
                    error = await deliver_file(self.client, self.settings, self.db, self.api, row, int(args[1]))
                except Exception as exc:
                    print("Вложение:", type(exc).__name__)
                    error = "Не удалось получить файл. Открой сообщение в группе."
                if error:
                    await self.api.send_message(self.owner_id, error)
        elif name == "refresh":
            self.refresh_event.set()
        else:
            await self.show(overview(self.db, self.now()), home(), mid)

    async def command(self, command):
        await self.display(command.lstrip("/"), self.panel_id())

    async def deliver(self):
        for row in reversed(rows(self.db, pending=True)):
            await self.show(*card(row, self.tz))
            with self.db.connect() as conn:
                conn.execute("UPDATE course_items SET notified=1 WHERE origin=?", (row["origin"],))

    async def handle(self, update):
        cb = update.get("callback_query")
        if cb:
            msg = cb.get("message", {})
            if cb.get("from", {}).get("id") != self.owner_id or msg.get("chat",{}).get("id", self.owner_id) != self.owner_id:
                return
            if not cb.get("data","").startswith("course:"):
                await self.api.answer_callback(cb["id"], "Открой новый список /tasks")
                return
            data = cb["data"][7:]
            mid = msg.get("message_id")
            if data.startswith("restore:"):
                key = data.partition(":")[2]
                target = next((r for r in rows(self.db, "task") if str(r["task_id"]) == key), None)
                if target and overdue(target, self.now()):
                    with self.db.connect() as conn:
                        conn.execute("UPDATE course_items SET restored_due=event WHERE origin=?", (target["origin"],))
                        conn.execute("UPDATE tasks SET hidden_until=NULL WHERE id=?", (target["task_id"],))
                    await self.api.answer_callback(cb["id"], "Снова в работе")
                else:
                    await self.api.answer_callback(cb["id"], "Задача уже обновлена")
                await self.display("overdue:0", mid)
                return
            if data.startswith(("done:", "tomorrow:", "hide:")):
                await self.callback(dict(cb, data=data))
                if mid:
                    if mid == self.panel_id():
                        await self.panel()
                    else:
                        await self.show("✓ Выполнено" if data.startswith("done:") else "План обновлён", home(), mid)
                return
            await self.api.answer_callback(cb["id"], "Получаю файл…" if data.startswith("file:") else
                                           "Обновляю…" if data == "refresh" else "")
            await self.display(data, mid)
            return
        msg = update.get("message", {})
        if (msg.get("from", {}).get("id") != self.owner_id or
                msg.get("chat", {}).get("type") != "private" or self._is_forwarded(msg)):
            return
        cmd = msg.get("text", "").strip().split("@", 1)[0]
        if cmd.startswith("/"):
            await self.command(cmd if cmd[1:] in MENU else "/help")
