import re #делает поиск по шаблону (регулярные)
from datetime import timedelta, timezone #2 инструмента берём из библиотеи :1)представляет длительность и с помощью него прога может прибавить 1 день час и тд 
#2)нужет для часового пояса
from .sources.telegram_folder import infer_due_at, DATE_DDMM, DATE_WORDS, MOSCOW
#возьми из тг фолдер 4 инструмента 1)определяет срок (возвращает понятный срок)2,3,4)помогает определять время в разных форматах 
LABELS = {"task": "Задания", "prep": "Подготовка", "news": "Объявления", "material": "Материалы"}
#подписи котегорий в словарь 

def classify(text, filename=""): #ищем конкретно категорию сообщения
    body = " ".join(text.casefold().replace("ё", "е").split())
          #джон собирает всё воедино с пробелом одним #приводим большие буквы к маленьким. меняем Ё ё на е .и сплитом убираем лишние пробелы
    both = body + " " + filename.casefold().replace("_", " ")
    #теперь в боф берм получившийся боди и добавляем к нему название файля(где заменено нижн подч на пробел)
    if not both.strip() or body.startswith("/"): #если проверять нечего или текст начитается со слеша ,тогда нан
        return None
    if re.search(r"можно ли|подскажите|кто (уже )?(сдал|сделал|решил)|а когда|а где", body):
        return None #возьми написанное как есть (с помощью r) поищи в боди слова ключевые вот эти
    if "?" in body and not filename and not re.search("домашнее задание:|напоминаю|необходимо", body):
        return None #есть ли воскл знак ,пустое ли имя файла,нет ли в сообщении слова ..... и всё это берём из боди
    if CHANGE.search(body) or CANCEL.search(body): ###############
        return "news" #мы берём из переменных слова которые с помощью сёрч ищем в боди и если находим ,то ньюс
    if re.search(r"не нужно|не надо|не требуется|задани\w* нет|не будет|отмен[яеи]|"
                 r"переносим|перенес[еули]|закончились|дедлайн\w* (продл|прош)", body): 
        if re.search(r"задани|сдава|защит|лекци|консультаци|пар[аыу]|расписани|контрольн|"
                     r"тем[ау]|экзамен|дедлайн|заняти|зачет|тест|согласовывать|\bдз\b", body):  #/w* -это любое колличество букв и цифр после него
            return "news"
        return None
    if EXAM.search(body) and not re.search(r"\b(дз|задание на дом|домашнее задание)\b", body): #\b -говорит найти дз как отдельное слово а не как часть другого
        return "prep"
    if re.search(r"\b(лаб[ау]|лабораторн\w*|принесите|нужно подготовить|решаем|нужно сделать|срок сдачи)\b", both):
        return "task"
    if re.search(r"\b(дз|д/з|домашк\w*|домашн\w* (задани|работ)\w*|решите|решить|выполните|"
                 r"сдайте|загрузите|прочитайте|выполнить|сдать|подготовьте|сдаем)\b|"
                 r"задание (к |на |№|для )|лабораторная (работа|№)|дедлайн\s*[:—-]?\s*\d", both): #\s*- это 0 или больше пробелов \d-1 цифра любая от 0 до 9
        return "task"
    if re.search(r"контрольн|\bк[./ ]?р\b|экзамен|зачет|коллоквиум|пересдач|"
                 r"\bтест(ы|а|ирование)?\b|повторите|подготовиться|к защит|вопросы к|разбор задач", both):
        return "prep"
    if re.search(r"консультаци|защит[аыу]|расписани|согласовывать|аудитори|обратите внимание|"
                 r"напоминаю|важно|правила сдачи|допуск|дедлайн|анкет|занятие (пройдет|будет)|срок сдачи|оценива", body):
        return "news"
    if re.search(r"\.(pdf|docx?|pptx?|ipynb|xlsx?)\b|материалы к|конспект лекции", both): #ищем именно точку
        return "material"
###################

def extract(text, filename, sent_at): # собирает результат (классификаыия,заголовок,дедлайн )
    kind = classify(text, filename)
    if not kind:
        return None
    clean = " ".join(re.sub(r"https?://\S+", "", text).split()) #ре сап у нас ищет ссылку обнуляет её,сплит из оставшегося текста убирает пробелы ,а джоин соед на слова пробелами(одним)
    if kind == "news":  #если категрия новости ,то включается обработка новостей ,в которой текст делиться на предл
        for sentence in re.split(r"(?<=[.!])\s+", clean):  #сначала ре сплит ищет проблы после точкеи или воскл знака и режет на предложения точками и воскл знаками 
         # дальше цикл рассматривает каждое предложение отдельно и в каждом ищет ключ слова
            if re.search(r"переносим|отмен|не будет|закончились", sentence, re.I):  #ре ай  это без учёта больших и мал букв
                clean = sentence 
                break
    title = clean or filename or "Материал по ссылке"
    due = course_date(text, sent_at)[0] if kind in ("task", "prep") else None # в тексте ищем дату дедлайна с условиямти классификации 
    #,а сет эт просто помогает понять относительную дату дедлайна относительно момента отправки сообщения
    return kind, title[:350] + ("…" if len(title) > 350 else ""), due
#мы с помощью ретёрн возваращ получивщие из фунцкции в код
#####################

WEEKDAY = re.compile(r"\b(понедельника?|вторника?|сред[ауы]|четверга?|пятниц[ауы]|суббот[ауы]|воскресень[ея])\b")
DAYS = ("понед", "втор", "сред", "четв", "пятн", "субб", "воск")
CLOCK = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
CHANGE = re.compile(r"\b(?:перенос(?:им|ится|ятся)?|перенес\w*|перен[её]с\w*|продл\w*|"
                    r"новый срок|новый дедлайн|сдвига\w*|вместо|теперь до|срок измен\w*)\b", re.I)
CANCEL = re.compile(r"отмен(?:или|яю|яем|яется|ена|ено|ен\b)|не будет|делать не нужно|сдавать не нужно", re.I)
EXAM = re.compile(r"\b(контрольн\w*|к[./ ]?р|экзамен\w*|зач[её]т\w*|тест(?:ы|а|ирование)?|коллоквиум\w*)\b", re.I)


def course_date(text, sent_at): #ищем в тексте дедлайн
    body = re.sub(r"https?://\S+", "", text.lower().replace("ё", "е"))
    base = sent_at.astimezone(MOSCOW) #берёт время отправки и переводит в московский час пояс
    if re.search(r"\b(?:перенос|перенес|продл|вместо)", body):
        target = re.split(r"\s+(?:на|до)\s+", body)
        if len(target) > 1:
            body = target[-1]
    body = re.sub(r"\bс\s+\d{1,2}\s+по\s+", "по ", body)
    clock = CLOCK.search(body)
    hour, minute = map(int, clock.groups()) if clock else (23, 59)
    # Exclude version and group numbers (e.g. R 1.3).
    matches = [m for pattern in (DATE_DDMM, DATE_WORDS) for m in pattern.finditer(body) #список всех дат найденных в тексте 
               if not re.search(r"(?:групп\w*|поток\w*|[rkк]|№|верси\w*)\s*$", body[:m.start()])] #дальше фильтрация если есть подсказка срока
    if matches:
        marked = [m for m in matches if re.search(r"\b(?:до|по|к|на|сдать|дедлайн)\s*[:–—]?\s*$", body[:m.start()])] #перебирает даты из мачемат и оставляет те ,у которых есть подсказки -воодные слова
        if len(marked or matches) != 1: #маркд это резкльтат фильтррации 
            return None, False
        raw = (marked or matches)[0].group()
        if raw.count(".") == 1 and len(raw.split(".")[1]) != 2:
            return None, False
        due = infer_due_at("до " + raw + (f" в {clock.group()}" if clock else ""), sent_at)
        return due, bool(clock)
    relative = re.search(r"\b(сегодня|завтра|послезавтра)\b", body)
    weekday = WEEKDAY.search(body)
    if relative:
        days = ("сегодня", "завтра", "послезавтра").index(relative.group())
    elif weekday:
        day = next(i for i, stem in enumerate(DAYS) if weekday.group().startswith(stem))
        days = (day - base.weekday()) % 7
        if re.search(r"следующ\w*|след\.", body) and day >= base.weekday():
            days += 7
    else:
        return None, False
    local = (base + timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return local.astimezone(timezone.utc), bool(clock)
