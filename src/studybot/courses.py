import json
import re
from datetime import datetime, timedelta, timezone
from telethon import functions, types, utils

from .course_rules import extract, CHANGE, CANCEL, EXAM, course_date
from .domain import TaskDraft
from .source_catalog import SOURCES
from .sources.telegram_folder import folder_key, message_url, SetupError


def initialize(db):
    db.initialize()
    with db.connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS course_items(
            origin TEXT PRIMARY KEY, subject TEXT, kind TEXT, title TEXT,
            sent TEXT, url TEXT, notified INTEGER NOT NULL)""")

        existing = {row[1] for row in conn.execute("PRAGMA table_info(course_items)")}
        for name in ("event", "precise", "files", "correction", "previous", "revision", "restored_due"):
            if name not in existing:
                conn.execute(f"ALTER TABLE course_items ADD COLUMN {name} TEXT DEFAULT ''")


def unique(values, description):
    if len(values) != 1:
        raise SetupError("Проверь источник " + description)
    return values[0]


async def resolve(client, settings, db):
    me = await client.get_me()
    if not me or me.id != settings.owner_id or me.bot:
        raise SetupError("Проверь владельца сессии")
    result = await client(functions.messages.GetDialogFiltersRequest())
    folder = unique([f for f in getattr(result, "filters", result)
                     if folder_key(getattr(f, "title", "")) == folder_key(settings.telegram_folder_name)], "ITMO")
    excluded = {utils.get_peer_id(p) for p in getattr(folder, "exclude_peers", [])}
    peers = {utils.get_peer_id(p): p for p in folder.include_peers + folder.pinned_peers
             if isinstance(p, (types.InputPeerChannel, types.InputPeerChat))
             and utils.get_peer_id(p) not in excluded}
    pinned = {s: db.source_cursor("bind:" + s.subject) for s in SOURCES}
    if all(pinned.values()):
        ids = {int(v.split(":")[1]) for v in pinned.values()}
        peers = {k: v for k, v in peers.items() if k in ids}
    groups = await client.get_entity(list(peers.values())) if peers else []
    topics = {}
    selected = []
    for s in SOURCES:
        group = unique([g for g in groups if getattr(g, "title", "") == s.chat
                        and not getattr(g, "left", False)], s.chat)
        cid = utils.get_peer_id(group)
        tid = 0
        if bool(getattr(group, "forum", False)) != bool(s.topic):
            raise SetupError("Изменился тип группы " + s.chat)
        if s.topic:
            if cid not in topics:
                page = await client(functions.messages.GetForumTopicsRequest(group, None, 0, 0, 100))
                topics[cid] = page.topics
            tid = unique([t.id for t in topics[cid] if getattr(t, "title", "") == s.topic], s.topic)
        token = f"{folder.id}:{cid}:{tid}"
        if pinned[s] and pinned[s] != token:
            raise SetupError("Изменился ID " + s.subject)
        selected.append((s, group, cid, tid))
    for s, _, cid, tid in selected:
        if not pinned[s]:
            db.update_source_state("bind:" + s.subject, f"{folder.id}:{cid}:{tid}")
    return selected


def belongs(msg, tid):
    if not tid:
        return True
    reply = msg.reply_to
    if not getattr(reply, "forum_topic", False):
        return tid == 1
    return (reply.reply_to_top_id or reply.reply_to_msg_id) == tid


def file_info(msg, group):
    if getattr(msg, "web_preview", None):
        return None
    if not getattr(msg, "document", None) and not getattr(msg, "photo", None):
        return None
    if getattr(msg, "sticker", None) or getattr(msg, "gif", None):
        return None
    file = msg.file
    return {"id": msg.id, "name": getattr(file, "name", None) or
            ("Фото.jpg" if msg.photo else "Вложение"),
            "size": getattr(file, "size", None) or 0,
            "blocked": bool(getattr(msg, "noforwards", False) or getattr(group, "noforwards", False)
                            or getattr(msg.media, "ttl_seconds", None))}

###########################################################

def candidate(msg, group, tid): #получает одно сообщение из тг ,передаёт в эестракт текст имя файла и время отправки
    text = msg.message or "" #возьми текст ,если текста нет то пустая строка
    file = file_info(msg, group) #если пикреплён файл к сообщению ,то приходит только информация о файле ,а не сам файлик
    name = file["name"] if file else getattr(msg.file, "name", "") or "" #выбирает имя вложения,если есть файл .Иначе пробуем взять поле нейм из файла сообщения
    item = extract(text, name, msg.date) #вызываем экстакт ,получаем категорию,заголовоок и срок
    reply = getattr(msg.reply_to, "reply_to_msg_id", None) #короче смотрим сообщение ответ 
    inferred_change = (reply and reply != tid and "?" not in text #как бы ставит пометку о переносе если видит краткий ответ с ключ словами
                       and re.match(r"^(?:теперь |сдать )?до\s", text.strip(), re.I))
    if inferred_change: #
        item = ("news", text[:350], None)
    if not item and not file:
        return None
    kind, title, due = item or ("material", name, None)
    if reply == tid:
        reply = None
    return dict(id=msg.id, sender=getattr(msg, "sender_id", None), date=msg.date,
                reply=reply, album=getattr(msg, "grouped_id", None), kind=kind,
                title=title, due=due, precise=bool(due and course_date(text, msg.date)[1]),
                change=bool(CHANGE.search(text) or inferred_change), cancel=bool(CANCEL.search(text)),
                target=course_date(text, msg.date) if CHANGE.search(text) or inferred_change else None,
                file=file, photo_only=bool(not item and getattr(msg, "photo", None)), edited=getattr(msg, "edit_date", None) or msg.date)

#################################################

def correlate(messages):
    """Only apply unambiguous same-author changes within one topic."""
    result = {}
    for m in sorted(messages, key=lambda x: x["id"]):
        row = dict(m, files=[m["file"]] if m["file"] else [], correction=None)
        prior = [v for v in result.values() if m["sender"] and v["sender"] == m["sender"]
                 and v["kind"] in ("task", "prep")]
        parent = result.get(m["reply"])
        if m["cancel"] and parent in prior and parent["edited"] <= m["edited"]:
            parent.update(kind="news", title="Отменено · " + parent["title"],
                          correction=m["id"], due=None, precise=False)
            continue
        if m["change"] and not m["cancel"] and m["target"][0]:
            targets = []
            if m["reply"]:
                if parent in prior:
                    targets = [parent]
            elif EXAM.search(m["title"]):
                exam = EXAM.search(m["title"]).group().casefold()[:4]
                targets = [v for v in prior if v["kind"] == "prep" and exam in v["title"].casefold()]
            elif re.search(r"дедлайн|срок сдачи", m["title"], re.I):
                targets = [v for v in prior if v["kind"] == "task"]
            if len(targets) == 1 and targets[0]["edited"] <= m["edited"]:
                original = targets[0]
                original["due"], original["precise"] = m["target"]
                original["correction"] = m["id"]
                original["files"].extend(row["files"])
                continue
            if EXAM.search(m["title"]):
                row["kind"] = "prep"
                row["due"], row["precise"] = m["target"]
        if m["file"] and m["kind"] == "material":
            for prev in reversed(prior):
                if (parent is prev or (m["album"] and prev["album"] == m["album"]) or
                        (not m["reply"] and (m["date"] - prev["date"]).total_seconds() <= 120)):
                    prev["files"].append(m["file"])
                    break
        if m["album"] and m["kind"] in ("task", "prep"):
            for prev in result.values():
                if prev["album"] == m["album"] and prev["sender"] == m["sender"] and prev["kind"] == "material":
                    row["files"].extend(prev["files"])
        if not m["photo_only"]:
            result[m["id"]] = row
    return result

###################################################

def save(db, source, row, cursor, first_pass):
    s, group, cid, tid = source
    origin = f"{cid}:{row['id']}"
    def link(mid):
        return message_url(cid, mid, getattr(group, "username", "") or "", tid) if mid else ""
    url = link(row["id"])
    kind, title = row["kind"], row["title"]
    event = row["due"].isoformat() if row["due"] else ""
    values = (kind, title, event, str(int(row["precise"])), json.dumps(row["files"]),
              link(row["correction"]))
    with db.connect() as conn:
        old = conn.execute("SELECT * FROM course_items WHERE origin=?", (origin,)).fetchone()
    if old and tuple(old[k] for k in ("kind","title","event","precise","files","correction")) == values:
        return
    initial = not cursor or (first_pass and row["id"] <= int(cursor)
                             and (row["correction"] or 0) <= int(cursor))
    changed = bool(old and old["revision"])
    previous = old["event"] if changed and old["event"] != event else ""
    if kind == "task":
        db.upsert(TaskDraft("telegram", origin, title[:155], subject=s.subject,
                            details=title if len(title)>155 else "", due_at=row["due"], url=url))
    with db.connect() as conn:
        if kind != "task":
            conn.execute("UPDATE tasks SET status='withdrawn' WHERE source_id=? AND status='active'", (origin,))
        else:
            conn.execute("UPDATE tasks SET status='active' WHERE source_id=? AND status='withdrawn'", (origin,))
        conn.execute("""INSERT INTO course_items(origin,subject,sent,url,kind,title,event,precise,files,
            correction,previous,revision,notified) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(origin) DO UPDATE SET kind=excluded.kind,title=excluded.title,event=excluded.event,
            restored_due=CASE WHEN course_items.event=excluded.event THEN course_items.restored_due ELSE '' END,
            precise=excluded.precise,files=excluded.files,correction=excluded.correction,
            previous=excluded.previous,revision=excluded.revision,notified=excluded.notified""",
            (origin, s.subject, row["date"].isoformat(), url, *values, previous,
             "update" if changed else "new", int(initial and not changed)))

#####################################################

async def scan(client, db, selected, now, cache=None, full=False):#асинк позваляет удобно переключаться между задачами во время ответа тг
    s, group, cid, tid = selected
    key = f"course:{cid}:{tid}"
    cursor = db.source_cursor(key)
    start = latest = int(cursor or 0)
    first_pass = cache is not None and key not in cache
    history = full or first_pass
    cutoff = now - timedelta(days=14)
    entries = {} if cache is None or history else dict(cache.get(key, {}))
    inspected = set()
    count = 0
    async for msg in client.iter_messages(group, reply_to=tid or None, min_id=0 if history else start):
        if (not history and msg.id <= start) or msg.date < cutoff:
            break
        if not belongs(msg, tid):
            continue
        latest = max(latest, msg.id)
        count += int(msg.id > start)
        inspected.add(msg.id)
        item = candidate(msg, group, tid)
        if item:
            entries[msg.id] = item
    entries = {k:v for k,v in entries.items() if v["date"] >= cutoff}
    if count or history:
        results = correlate(entries.values())
        missing = [(f"{cid}:{mid}",) for mid in inspected - results.keys()]
        if missing:
            with db.connect() as conn:
                conn.executemany("UPDATE course_items SET kind='withdrawn',notified=1 WHERE origin=?", missing)
                conn.executemany("UPDATE tasks SET status='withdrawn' WHERE source_id=? AND status='active'", missing)
        for row in results.values():
            save(db, selected, row, cursor, first_pass)
    if cache is not None:
        cache[key] = entries
    db.update_source_state(key, str(latest))
    return count

##################################################################м

async def sync(client, settings, db, cache=None, full=False):
    now = datetime.now(timezone.utc)
    selected = await resolve(client, settings, db)
    for source in selected:
        count = await scan(client, db, source, now, cache, full)
        if count:
            print(source[0].subject, count, flush=True)
