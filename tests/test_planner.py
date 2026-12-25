import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from studybot.db import Database
from studybot.domain import TaskDraft
from studybot.planner import rank_task, today_plan
from studybot.sources.ical import parse_ical
from studybot.sources.telegram_folder import draft_from_message


NOW = datetime(2026, 9, 23, 12, 0, tzinfo=timezone.utc)


class StudyBotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.sqlite3")
        self.db.initialize()

    def tearDown(self):
        self.tmp.cleanup()

    def test_upsert_deduplicates_source_task(self):
        draft = TaskDraft("lms", "42", "Лабораторная", due_at=NOW + timedelta(days=2))
        first = self.db.upsert(draft)
        second = self.db.upsert(TaskDraft("lms", "42", "Лабораторная (updated)", due_at=NOW + timedelta(days=3)))
        self.assertEqual(first, second)
        self.assertEqual(len(self.db.active_tasks()), 1)
        self.assertIn("updated", self.db.active_tasks()[0].title)

    def test_one_attempt_is_prioritized(self):
        ordinary_id = self.db.upsert(TaskDraft("x", "1", "Обычная", due_at=NOW + timedelta(days=4)))
        test_id = self.db.upsert(TaskDraft("x", "2", "Тест", due_at=NOW + timedelta(days=4), one_attempt=True))
        tasks = {task.id: task for task in self.db.active_tasks()}
        self.assertGreater(rank_task(tasks[test_id], NOW).score, rank_task(tasks[ordinary_id], NOW).score)

    def test_today_plan_includes_urgent_even_over_budget(self):
        self.db.upsert(TaskDraft("x", "1", "Срочно", due_at=NOW + timedelta(hours=3), estimated_minutes=300))
        plan = today_plan(self.db.active_tasks(), NOW, budget_minutes=30)
        self.assertEqual([x.task.title for x in plan], ["Срочно"])

    def test_ical_import(self):
        data = """BEGIN:VCALENDAR
BEGIN:VEVENT
UID:abc
DTSTART:20260929T170000Z
SUMMARY:Введение в ИИ
DESCRIPTION:Сдать лабораторную
URL:https://lms.itmo.ru/mod/assign/view.php?id=46655
END:VEVENT
END:VCALENDAR
"""
        tasks = parse_ical(data)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].source_id, "abc")
        self.assertEqual(tasks[0].due_at, datetime(2026, 9, 29, 17, 0, tzinfo=timezone.utc))

    def test_telegram_task_detection(self):
        draft = draft_from_message(-100123, "Python", 77, "ДЗ: пройти тест до 27.09, одна попытка", NOW)
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertTrue(draft.one_attempt)
        self.assertEqual(draft.due_at.day, 27)

    def test_russian_month_deadline(self):
        draft = draft_from_message(
            -100123,
            "Python",
            78,
            "Открыт тест. Попытка одна, до 27 сентября",
            NOW,
        )
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual((draft.due_at.month, draft.due_at.day), (9, 27))

    def test_russian_deadline_uses_moscow_time_and_explicit_year(self):
        draft = draft_from_message(
            -100123,
            "ИИ",
            79,
            "Лабораторная: сдать 29 сентября 2026 до 20:00",
            NOW,
        )
        self.assertIsNotNone(draft)
        assert draft is not None
        self.assertEqual(draft.due_at, datetime(2026, 9, 29, 17, 0, tzinfo=timezone.utc))

    def test_subgroup_number_is_not_deadline(self):
        draft = draft_from_message(-100123, "Python", 80,
                                   "Лабораторная для подгруппы 1.7", NOW)
        self.assertIsNotNone(draft)
        self.assertIsNone(draft.due_at)

    def test_schedule_range(self):
        self.db.upsert_schedule_event("my_itmo", "1", "Python", NOW + timedelta(hours=2), location="266")
        self.db.upsert_schedule_event("my_itmo", "2", "Later", NOW + timedelta(days=3))
        events = self.db.upcoming_schedule(NOW, NOW + timedelta(days=2))
        self.assertEqual([event.title for event in events], ["Python"])


if __name__ == "__main__":
    unittest.main()
