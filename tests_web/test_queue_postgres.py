"""Границы транзакций очереди. Нужны независимые сеансы PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connection
from django.utils import timezone

from tests.helpers import add_item, tiny
from timetable.models import SolveRun
from timetable.services import runs, variants
from timetable.services.problem import import_problem

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Нужен PostgreSQL"),
]
R = SolveRun.Status


@pytest.fixture
def semester():
    problem = tiny()
    add_item(problem, "one")
    return import_problem(problem, "Тест очереди")[0]


def race(*actions):
    ready = Barrier(len(actions))

    def worker(action):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '5s'")
                cursor.execute("SELECT pg_backend_pid()")
                pid = cursor.fetchone()[0]
            ready.wait(timeout=10)
            return pid, action()
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=len(actions)) as pool:
        results = list(pool.map(worker, actions))
    assert len({pid for pid, _ in results}) == len(actions)
    return [result for _, result in results]


def test_parallel_enqueue(semester):
    def submit():
        try:
            return "created", runs.enqueue(semester).pk
        except runs.RunConflict as conflict:
            assert conflict.active is not None
            return "conflict", conflict.active.pk

    results = race(submit, submit)
    run = semester.runs.get()
    assert run.status == R.QUEUED
    assert sorted(results) == [("conflict", run.pk), ("created", run.pk)]


def test_parallel_claim(semester):
    run = runs.enqueue(semester)
    claims = race(runs.claim_next, runs.claim_next)
    assert [claim.pk for claim in claims if claim] == [run.pk]
    run.refresh_from_db()
    assert run.status == R.RUNNING and run.started_at and run.heartbeat_at
    assert runs.claim_next() is None


def test_cancel_during_claim(semester):
    run = runs.enqueue(semester)
    claimed, _ = race(runs.claim_next, lambda: runs.request_cancel(run))
    run.refresh_from_db()
    if claimed is None:
        assert run.status == R.CANCELLED and run.finished_at and not run.started_at
    else:
        assert claimed.pk == run.pk and run.status == R.RUNNING and run.cancel_requested
    assert runs.claim_next() is None


def test_parallel_recovery(semester):
    stale = runs.enqueue(semester, start_now=True)
    now = timezone.now() + 2 * runs.STALE_AFTER
    assert sorted(race(lambda: runs.recover_stale(now), lambda: runs.recover_stale(now))) == [0, 1]
    stale.refresh_from_db()
    assert stale.status == R.FAILED and stale.finished_at == now
    retry = runs.enqueue(semester)
    assert runs.claim_next() == retry
    assert runs.recover_stale() == 0


def test_late_worker_after_recovery(semester, monkeypatch):
    run = runs.enqueue(semester, start_now=True, workers=1, variants=1)
    solve = runs.solve_problem
    recovered = []

    def replace_worker():
        assert runs.recover_stale(timezone.now() + 2 * runs.STALE_AFTER) == 1
        recovered.append((semester.runs.get(pk=run.pk), runs.enqueue(semester)))

    def solve_before_recovery(*args, **kwargs):
        result = solve(*args, **kwargs)
        assert result[1].variants
        # Другой сеанс успел восстановить запуск между поиском и записью.
        race(replace_worker)
        return result

    monkeypatch.setattr(runs, "solve_problem", solve_before_recovery)
    assert runs.execute(run) == (None, [])
    ((previous, retry),) = recovered
    run.refresh_from_db()
    assert (run.status, run.finished_at, run.message) == (R.FAILED, previous.finished_at, previous.message)
    assert not run.variants.exists()
    assert runs.claim_next() == retry


def test_save_failure_rolls_back_all_variants(semester, monkeypatch):
    run = runs.enqueue(semester, start_now=True, workers=1, variants=2, min_diff=1)
    original = variants.save_variant
    saved = []
    visible = []

    def fail_second(*args, **kwargs):
        variant = original(*args, **kwargs)
        saved.append(variant.pk)
        if len(saved) == 2:
            visible.extend(race(lambda: semester.variants.count()))
            raise RuntimeError("Ошибка записи второго варианта")
        return variant

    monkeypatch.setattr(variants, "save_variant", fail_second)
    runs.execute(run)
    assert len(saved) == 2
    assert visible == [0]
    assert run.status == R.FAILED
    assert race(lambda: semester.variants.count()) == [0]
    assert runs.enqueue(semester).status == R.QUEUED
