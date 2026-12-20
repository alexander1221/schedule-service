import pytest

from scheduler.generator import GenParams, generate
from timetable.services.problem import import_problem


@pytest.fixture
def dispatcher(db):
    from django.contrib.auth.models import Group
    from django.core.management import call_command

    from accounts.models import User

    call_command("init_roles")
    user = User.objects.create_user("disp@college.example", "pass-12345-word", is_staff=True)
    user.groups.add(Group.objects.get(name="Диспетчер"))
    return user


@pytest.fixture
def synthetic(db):
    """Небольшой синтетический семестр в БД: (семестр, карта id, посаженное расписание, исходная задача)."""
    g = generate(GenParams(seed=3, n_groups=6, n_teachers=14, courses=2, n_blocks=1, n_merges=0, n_pins=1))
    sem, ids = import_problem(g.problem, "Тестовый семестр")
    from accounts.models import User
    from timetable.models import TeacherGapDecision

    author = User.objects.create_user("synthetic@example.org")
    for key, limits in g.problem.gap_limits.items():
        TeacherGapDecision.objects.create(
            semester=sem,
            teacher_id=ids.teachers[key],
            author=author,
            reason="Синтетический эталон",
            granted=True,
            minutes=limits.minutes,
            per_day=limits.per_day,
            per_week=limits.per_week,
        )
    return sem, ids, g.planted, g.problem


@pytest.fixture
def admin_client_ru(db, client):
    from accounts.models import User

    user = User.objects.create_superuser("admin@college.example", "pass-12345-word")
    client.force_login(user)
    return client


@pytest.fixture
def local_transport(monkeypatch):
    """Передать запросы urllib в Django Client, включая заголовок авторизации."""
    import io
    import urllib.request
    from urllib.error import HTTPError

    from django.test import Client

    urlopen = urllib.request.urlopen

    def send(request, timeout):
        if request.host != "testserver":
            return urlopen(request, timeout=timeout)
        response = Client().generic(
            request.method,
            request.selector,
            request.data or b"",
            content_type="application/json",
            HTTP_AUTHORIZATION=request.get_header("Authorization"),
        )
        stream = io.BytesIO(response.content)
        if response.status_code >= 400:
            raise HTTPError(request.full_url, response.status_code, "", {}, stream)
        return stream

    monkeypatch.setattr("urllib.request.urlopen", send)
    return "https://testserver"
