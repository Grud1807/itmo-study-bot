from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from studybot.db import Database
from studybot.domain import TaskDraft
from studybot.settings import Settings


settings = Settings.from_env()
db = Database(settings.database_path)
db.initialize()
moscow = ZoneInfo("Europe/Moscow")

db.upsert(
    TaskDraft(
        source="lms",
        source_id="assignment:46655",
        subject="Инструментальные возможности ИИ",
        title="1. Введение в ИИ",
        details="Выполнить три части, вывод и подготовиться к защите.",
        url="https://lms.itmo.ru/mod/assign/view.php?id=46655",
        due_at=datetime(2026, 9, 29, 20, 0, tzinfo=moscow),
        estimated_minutes=180,
        submission_method="ITMO LMS",
    )
)

db.upsert(
    TaskDraft(
        source="futoke",
        source_id="python:first-test:variables-output",
        subject="Программирование на Python",
        title="Первый тест: переменные и пользовательский вывод",
        details="Одна попытка, 30 минут на прохождение.",
        url="https://de.futoke.ru/course/view.php?id=35",
        due_at=datetime(2026, 9, 27, 23, 59, tzinfo=moscow),
        estimated_minutes=30,
        one_attempt=True,
        submission_method="de.futoke.ru",
    )
)

print("Initial tasks saved to {}".format(settings.database_path))
