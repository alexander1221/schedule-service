"""Проверка реального ожидания блокировки при отзыве согласия."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from time import monotonic, sleep
from unittest import skipUnless

from django.db import connection, transaction
from django.test import TransactionTestCase

from accounts.models import User
from scheduler.domain import Assignment, Schedule, Week
from tests.helpers import add_item, tiny
from timetable.models import TeacherGapDecision
from timetable.services.problem import build_problem, import_problem
from timetable.services.variants import ApproveError, approve_variant, save_variant


@skipUnless(connection.vendor == "postgresql", "Проверка блокировки семестра в PostgreSQL")
class GapLockingTests(TransactionTestCase):
    def test_approval_waits_for_revocation_and_rereads_consent(self):
        p = tiny()
        rows = []
        for pair in ("2", "4"):
            add_item(p, pair)
            rows.append(Assignment(pair, Week.BOTH, f"1-{pair}", "r1"))
        sem, ids = import_problem(p, "Concurrent")
        author = User.objects.create_user("test@example.org")
        data = dict(semester=sem, teacher_id=ids.teachers["t1"], author=author, reason="test")
        TeacherGapDecision.objects.create(**data, granted=True, minutes=140, per_day=1, per_week=1)
        variant = save_variant(sem, build_problem(sem), ids.schedule(Schedule(rows)), "Test")
        backend = Queue()

        def approve():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    backend.put(cursor.fetchone()[0])
                approve_variant(variant)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                TeacherGapDecision.objects.create(**data, granted=False)
                future = pool.submit(approve)
                pid = backend.get(timeout=10)
                deadline = monotonic() + 10
                with connection.cursor() as cursor:
                    while True:
                        cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                        if cursor.fetchone()[0]:
                            break
                        if future.done():
                            future.result()
                            self.fail("Утверждение завершилось до фиксации отзыва")
                        self.assertLess(monotonic(), deadline, "Не обнаружена блокировка утверждения")
                        sleep(0.02)
            with self.assertRaisesRegex(ApproveError, "нет согласия"):
                future.result(timeout=10)
        variant.refresh_from_db()
        self.assertEqual(variant.status, variant.Status.DRAFT)
