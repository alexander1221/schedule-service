"""API /api/v1/: вход (токен, сессия), права, семестры, пожелания, закрепления, запуски, варианты."""

import datetime as dt

import pytest
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from accounts.models import ApiToken, User
from timetable import models as m
from timetable.services.problem import create_semester
from timetable.services.variants import save_variant

pytestmark = pytest.mark.django_db
API = "/api/v1"


@pytest.fixture
def api(dispatcher):
    """Клиент с токеном диспетчера (так будет ходить MCP-сервер)."""
    _, raw = ApiToken.issue(dispatcher, "тест")
    return Client(HTTP_AUTHORIZATION=f"Bearer {raw}")


@pytest.fixture
def variant(synthetic):
    sem, ids, planted, _ = synthetic
    from timetable.services.problem import build_problem

    p = build_problem(sem)
    return save_variant(sem, p, ids.schedule(planted), "Посаженное")


def jpost(c, url, data=None, **kw):
    return c.post(url, data or {}, content_type="application/json", **kw)


def jpatch(c, url, data):
    return c.patch(url, data, content_type="application/json")


# ------------------------------------------------------------------ вход и права


def test_anonymous_and_bad_token_rejected(synthetic):
    assert Client().get(f"{API}/semesters").status_code == 401
    assert Client(HTTP_AUTHORIZATION="Bearer rsp_wrong").get(f"{API}/semesters").status_code == 401


def test_token_lifecycle(dispatcher, synthetic):
    tok, raw = ApiToken.issue(dispatcher, "агент")
    assert raw.startswith("rsp_") and tok.prefix == raw[:12] and raw not in tok.key_hash
    c = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")
    me = c.get(f"{API}/me").json()
    assert me["email"] == "disp@college.example" and "timetable.add_solverun" in me["permissions"]
    tok.refresh_from_db()
    assert tok.last_used_at is not None
    tok.revoked_at = timezone.now()
    tok.save()
    assert c.get(f"{API}/me").status_code == 401
    tok2, raw2 = ApiToken.issue(dispatcher, "истёк", days=1)
    ApiToken.objects.filter(pk=tok2.pk).update(expires_at=timezone.now() - dt.timedelta(minutes=1))
    assert Client(HTTP_AUTHORIZATION=f"Bearer {raw2}").get(f"{API}/me").status_code == 401


def test_token_of_non_staff_user_rejected(synthetic):
    u = User.objects.create_user("teacher@college.example", "pass-12345-word")
    _, raw = ApiToken.issue(u, "x")
    assert Client(HTTP_AUTHORIZATION=f"Bearer {raw}").get(f"{API}/me").status_code == 401


def test_permissions_enforced(synthetic):
    call_command("init_roles")
    u = User.objects.create_user("staff@college.example", "pass-12345-word", is_staff=True)  # без ролей
    _, raw = ApiToken.issue(u, "x")
    c = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")
    r = c.get(f"{API}/semesters")
    assert r.status_code == 403 and "Недостаточно прав" in r.json()["detail"]


def test_session_auth_requires_csrf_for_changes(dispatcher, synthetic):
    sem = synthetic[0]
    c = Client(enforce_csrf_checks=True)
    c.force_login(dispatcher)
    assert c.get(f"{API}/semesters").status_code == 200
    assert jpost(c, f"{API}/semesters/{sem.pk}/runs", {}).status_code == 403  # без X-CSRFToken
    c.get("/admin/")  # выдаёт cookie csrftoken
    token = c.cookies["csrftoken"].value
    assert jpost(c, f"{API}/semesters/{sem.pk}/runs", {}, HTTP_X_CSRFTOKEN=token).status_code == 201


def test_create_api_token_command(dispatcher, capsys):
    call_command("create_api_token", dispatcher.email, "--name", "mcp")
    raw = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("rsp_"))
    assert Client(HTTP_AUTHORIZATION=f"Bearer {raw}").get(f"{API}/me").status_code == 200


# ------------------------------------------------------------------ семестры, пожелания, закрепления


def test_semesters_and_precheck(api, synthetic):
    sem = synthetic[0]
    lst = api.get(f"{API}/semesters").json()
    assert [x["id"] for x in lst] == [sem.pk]
    assert lst[0]["days"] == [1, 2, 3, 4, 5] and lst[0]["active_run_id"] is None
    pc = api.get(f"{API}/semesters/{sem.pk}/precheck").json()
    assert pc["ok"] and pc["stats"]["items"] > 0
    assert api.get(f"{API}/semesters/999999").json() == {"detail": "Не найдено"}


def test_prefs_patch_merges_and_validates(api, synthetic):
    sem = synthetic[0]
    t = api.get(f"{API}/semesters/{sem.pk}/teachers").json()[0]
    url = f"{API}/semesters/{sem.pk}/teachers/{t['id']}/prefs"
    before = api.get(url).json()["prefs"]
    odd = jpatch(api, url, {"week": "odd", "set": {"5-4": 0}}).json()
    assert odd["odd_prefs"] == {"5-4": 0} and odd["prefs"] == before and not odd["even_prefs"]
    assert jpatch(api, url, {"week": "odd", "reset": ["5-4"]}).json()["odd_prefs"] == {}
    r = jpatch(api, url, {"set": {"5-4": -2, "4-6": 2}})
    assert r.status_code == 200, r.content
    got = r.json()["prefs"]
    assert got["5-4"] == -2 and got["4-6"] == 2
    assert {k: v for k, v in got.items() if k not in ("5-4", "4-6")} == {
        k: v for k, v in before.items() if k not in ("5-4", "4-6")
    }
    assert jpatch(api, url, {"reset": ["5-4"]}).json()["prefs"].get("5-4") is None
    assert jpatch(api, url, {"set": {"7-1": 1}}).status_code == 400  # нет воскресенья
    assert jpatch(api, url, {"set": {"1-1": 3}}).status_code == 400


def test_items_and_pins(api, synthetic):
    sem = synthetic[0]
    items = api.get(f"{API}/semesters/{sem.pk}/items").json()
    assert items and {"discipline", "teachers", "groups", "pins"} <= set(items[0])
    t_id = items[0]["teachers"][0]["id"]
    assert all(
        any(t["id"] == t_id for t in it["teachers"])
        for it in api.get(f"{API}/semesters/{sem.pk}/items?teacher_id={t_id}").json()
    )
    free_item = next(it for it in items if not it["pins"])
    r = jpost(api, f"{API}/semesters/{sem.pk}/pins", {"item_id": free_item["id"], "day": 4, "pair": 6})
    assert r.status_code == 201, r.content
    pin = r.json()
    assert pin["week"] == "both" and pin["day"] == 4
    again = jpost(api, f"{API}/semesters/{sem.pk}/pins", {"item_id": free_item["id"], "day": 4, "pair": 6})
    assert again.status_code == 409
    no_slot = jpost(api, f"{API}/semesters/{sem.pk}/pins", {"item_id": free_item["id"], "day": 4, "pair": 11})
    assert no_slot.status_code == 400
    assert api.delete(f"{API}/pins/{pin['id']}").status_code == 204
    assert not m.Pin.objects.filter(pk=pin["id"]).exists()


# ------------------------------------------------------------------ запуски расчёта


def test_preview_matches_scenario_without_mutating_profile_or_queue(api, synthetic, settings):
    settings.SOLVER_MAX_WORKERS = 2
    sem = synthetic[0]
    base = f"{API}/semesters/{sem.pk}"
    preset = m.WeightPreset.objects.create(
        name="Проверка", weights={"teacher_gaps": 91}, mode="lex", pref_cost={"1": -3}, lex_levels=[["teacher_gaps"]]
    )
    options = {"preset_id": preset.pk, "seed": 0, "workers": 8}
    response = jpost(api, base + "/runs/preview", options)
    assert response.status_code == 200, response.content
    data = response.json()
    assert data["effective"]["workers"] == 2 and data["requested_workers"] == 8
    assert data["supplied"] == ["preset_id", "seed", "workers"]
    assert data["preset_weights"] == ["teacher_gaps"] and data["profile"]["weights"]["teacher_gaps"] == 91
    assert data["profile"]["pref_cost"]["1"] == -3 and data["preset_levels"]
    assert data["profile"]["weights"]["group_gaps"] == data["builtin"]["weights"]["group_gaps"]
    assert not sem.runs.exists() and not sem.scenarios.exists()
    preset.refresh_from_db()
    assert preset.weights == {"teacher_gaps": 91}
    obj = jpost(api, base + "/scenarios", {"name": "Опыт", "options": options}).json()
    run = jpost(api, f"{API}/scenarios/{obj['id']}/runs").json()
    assert run["workers"] == data["effective"]["workers"]
    assert sem.runs.get().input_snapshot["profile"] == data["profile"]


def test_preview_defaults_and_errors(api, synthetic):
    sem = synthetic[0]
    url = f"{API}/semesters/{sem.pk}/runs/preview"
    m.WeightPreset.objects.update(is_default=False)
    data = jpost(api, url).json()
    assert data["profile"] == data["builtin"] and not data["supplied"]
    preset = m.WeightPreset.objects.create(name="Основной", is_default=True)
    assert jpost(api, url).json()["effective"]["preset_id"] == preset.pk
    assert jpost(api, url, {"preset_id": preset.pk + 100}).status_code == 400
    assert jpost(api, url, {"workers": 0}).status_code == 422
    assert jpost(Client(), url).status_code == 401
    assert not sem.runs.exists()


def test_runs_create_conflict_cancel(api, synthetic, settings):
    settings.SOLVER_MAX_WORKERS = 2
    sem = synthetic[0]
    r = jpost(api, f"{API}/semesters/{sem.pk}/runs", {"time_limit_s": 60, "variants": 2, "workers": 8})
    assert r.status_code == 201, r.content
    run = r.json()
    assert run["status"] == "queued" and run["workers"] == 2 and run["variants_requested"] == 2
    c = jpost(api, f"{API}/semesters/{sem.pk}/runs", {})
    assert c.status_code == 409 and c.json()["active_run_id"] == run["id"]
    assert api.get(f"{API}/semesters/{sem.pk}").json()["active_run_id"] == run["id"]
    assert api.get(f"{API}/runs/{run['id']}?log=true").json()["log"] == ""
    assert jpost(api, f"{API}/runs/{run['id']}/cancel").json()["status"] == "cancelled"
    assert [x["id"] for x in api.get(f"{API}/semesters/{sem.pk}/runs").json()] == [run["id"]]
    assert jpost(api, f"{API}/semesters/{sem.pk}/runs", {"time_limit_s": 5}).status_code == 422  # меньше 10 с
    assert jpost(api, f"{API}/semesters/{sem.pk}/runs", {"time_limit_s": 10}).status_code == 201


def test_run_reference_must_be_same_semester(api, synthetic, variant):
    other = create_semester("Другой", dt.date(2026, 9, 1))
    r = jpost(api, f"{API}/semesters/{other.pk}/runs", {"reference_variant_id": variant.pk})
    assert r.status_code == 404


@pytest.mark.django_db(transaction=True)
def test_run_via_api_processed_by_worker(api, synthetic):
    sem = synthetic[0]
    run = jpost(api, f"{API}/semesters/{sem.pk}/runs", {"time_limit_s": 10, "variants": 1, "workers": 2}).json()
    call_command("solve_worker", "--once")
    got = api.get(f"{API}/runs/{run['id']}").json()
    assert got["status"] == "done", got["message"]
    assert len(got["variant_ids"]) == 1
    v = api.get(f"{API}/variants/{got['variant_ids'][0]}").json()
    assert v["run_id"] == run["id"] and v["breakdown"]


# ------------------------------------------------------------------ варианты


def test_variant_views(api, synthetic, variant):
    sem = synthetic[0]
    assert [x["id"] for x in api.get(f"{API}/semesters/{sem.pk}/variants").json()] == [variant.pk]
    groups = api.get(f"{API}/variants/{variant.pk}/entities?by=group").json()
    g = api.get(f"{API}/variants/{variant.pk}/grid?by=group&key={groups[0]['id']}&week=odd").json()
    assert g["name"] == groups[0]["name"] and len(g["days"]) == 5 and g["rows"]
    entries = [e for row in g["rows"] for cell in row["cells"] for e in cell]
    # синтетика с синхронным блоком: записи блока помечены id и названием блока
    blocks = m.SyncBlock.objects.filter(semester=sem)
    if blocks.exists():
        all_entries = []
        for grp in groups:
            gg = api.get(f"{API}/variants/{variant.pk}/grid?by=group&key={grp['id']}&week=odd").json()
            all_entries += [e for row in gg["rows"] for cell in row["cells"] for e in cell]
        blk = blocks.first()
        assert any(e["block_id"] == str(blk.pk) and e["block"] == blk.name for e in all_entries)
    assert entries and all(e["lessons"] for e in entries)  # интерфейсу нужно, что переносить
    lesson = entries[0]["lessons"][0]
    assert lesson["week"] in ("both", "odd") and variant.assignments.filter(item_id=lesson["item_id"]).exists()
    assert api.get(f"{API}/variants/{variant.pk}/grid?by=group&key=nope").status_code == 400
    fr = api.get(f"{API}/variants/{variant.pk}/free-rooms?day=1&pair_from=1&pair_to=2").json()
    assert all({"name", "free_pairs", "fully_free"} <= set(x) for x in fr)


def test_check_as_is_and_with_move(api, variant):
    base = jpost(api, f"{API}/variants/{variant.pk}/check").json()
    assert base["ok"] and base["delta"] == 0 and base["total"] == base["base_total"]
    a = variant.assignments.exclude(item=None).first()
    # перенос на занятый группой слот почти наверняка что-то нарушит; главное — честный пересчёт
    mv = {"item_id": a.item_id, "week": a.week, "day": a.day, "pair": a.pair, "to_day": a.day, "to_pair": a.pair}
    same = jpost(api, f"{API}/variants/{variant.pk}/check", {"moves": [mv]}).json()
    assert same["ok"] and same["delta"] == 0
    # перенос на занятое время другого занятия того же преподавателя → нарушение знает клетку и элементы
    b = (
        variant.assignments.filter(item__teachers__in=a.item.teachers.all(), week=a.week)
        .exclude(item_id=a.item_id)
        .exclude(day=a.day, pair=a.pair)
        .first()
    )
    assert b is not None  # синтетика детерминирована: у преподавателя есть другие занятия
    if b is not None:
        clash = jpost(
            api, f"{API}/variants/{variant.pk}/check", {"moves": [{**mv, "to_day": b.day, "to_pair": b.pair}]}
        )
        hard = clash.json()["hard"]
        tc = [v for v in hard if v["code"] == "teacher_conflict"]
        assert tc and tc[0]["slot"] == f"{b.day}-{b.pair}" and a.item_id in tc[0]["items"]
    other_day = 1 if a.day != 1 else 2
    moved = jpost(api, f"{API}/variants/{variant.pk}/check", {"moves": [{**mv, "to_day": other_day}]}).json()
    assert moved["total"] != base["total"] or not moved["ok"] or moved["delta"] == 0
    bad = jpost(api, f"{API}/variants/{variant.pk}/check", {"moves": [{**mv, "pair": 12}]})
    assert bad.status_code == 400
    variant.refresh_from_db()
    assert variant.assignments.count() > 0  # вариант не меняется


def test_approve_and_diff(api, synthetic, variant, dispatcher, client):
    sem, ids, planted, _ = synthetic
    from timetable.services.problem import build_problem

    p = build_problem(sem)
    # второй вариант: одно занятие перенесено на другой день
    sched = ids.schedule(planted)
    a0 = sched.assignments[0]
    day, pair = a0.slot_id.split("-")
    new_slot = f"{1 if day != '1' else 2}-{pair}"
    sched.assignments[0] = type(a0)(a0.item_id, a0.week, new_slot, a0.room_id, a0.teacher_remote)
    v2 = save_variant(sem, p, sched, "Изменённый")
    assert api.post(f"{API}/variants/{v2.pk}/diff").status_code == 405
    assert api.get(f"{API}/variants/{v2.pk}/diff").status_code == 400  # нет утверждённого и эталона
    assert jpost(api, f"{API}/variants/{variant.pk}/approve").status_code == 403
    client.force_login(dispatcher)
    r = jpost(client, f"{API}/variants/{variant.pk}/approve")
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert api.get(f"{API}/semesters/{sem.pk}").json()["approved_variant_id"] == variant.pk
    d = api.get(f"{API}/variants/{v2.pk}/diff").json()  # по умолчанию — с утверждённым
    assert d["against_variant_id"] == variant.pk
    assert d["moved"] >= 1 and len(d["changes"]) == 1
    ch = d["changes"][0]
    assert ch["item_id"] == a0.item_id and ch["kind"] == "перенос" and ch["before"] and ch["after"]
    assert ch["after"][0]["label"]
    same = api.get(f"{API}/variants/{variant.pk}/diff?against={variant.pk}").json()
    assert same["changes"] == [] and same["moved"] == 0


def test_changes_are_logged_with_token_name(api, synthetic):
    from django.contrib.admin.models import LogEntry

    sem = synthetic[0]
    t = m.Teacher.objects.filter(items__semester=sem).first()
    jpatch(api, f"{API}/semesters/{sem.pk}/teachers/{t.pk}/prefs", {"set": {"5-4": -2}})
    run = jpost(api, f"{API}/semesters/{sem.pk}/runs", {"time_limit_s": 10}).json()
    jpost(api, f"{API}/runs/{run['id']}/cancel")
    msgs = [e.change_message for e in LogEntry.objects.order_by("pk")]
    assert msgs[0].startswith("Пожелания 5-4: -2 — через API, токен «тест»")
    assert "Расчёт поставлен в очередь" in msgs[1] and "Остановка расчёта" in msgs[2]
    url = f"{API}/semesters/{sem.pk}/teachers/{t.pk}/prefs"
    for week, label in (("odd", "нечётная"), ("even", "чётная")):
        assert jpatch(api, url, {"week": week, "set": {"5-4": 0}}).status_code == 200
        message = LogEntry.objects.latest("pk").change_message
        assert message.startswith(f"Пожелания ({label} неделя) 5-4: +0 — через API, токен «тест»")
    assert all(e.user.email == "disp@college.example" for e in LogEntry.objects.all())


def _rebuild_move(variant):
    a = variant.assignments.filter(item__sync_block=None, item__merge_group=None).first()
    used = set(variant.assignments.filter(item_id=a.item_id).values_list("day", "pair"))
    day, pair = next(
        (d, p) for d in variant.semester.days for p in variant.semester.pair_numbers() if (d, p) not in used
    )
    return {"item_id": a.item_id, "week": a.week, "day": a.day, "pair": a.pair, "to_day": day, "to_pair": pair}


def test_rebuild_api_is_atomic_and_logs_operation(api, variant):
    from django.contrib.admin.models import LogEntry

    move = _rebuild_move(variant)
    m.Pin.objects.get_or_create(item_id=move["item_id"], week=move["week"], day=move["day"], pair=move["pair"])
    r = jpost(api, f"{API}/variants/{variant.pk}/rebuild", {"moves": [move], "time_limit_s": 10})
    assert r.status_code == 201, r.content
    assert r.json()["reference_variant_id"] == variant.pk
    assert m.Pin.objects.filter(
        item_id=move["item_id"], week=move["week"], day=move["to_day"], pair=move["to_pair"]
    ).exists()
    assert not m.Pin.objects.filter(
        item_id=move["item_id"], week=move["week"], day=move["day"], pair=move["pair"]
    ).exists()
    assert "Переносы и пересборка" in LogEntry.objects.latest("pk").change_message
    before = list(m.Pin.objects.order_by("pk").values())
    conflict = jpost(api, f"{API}/variants/{variant.pk}/rebuild", {"moves": [move]})
    assert conflict.status_code == 409 and conflict.json()["active_run_id"] == r.json()["id"]
    assert list(m.Pin.objects.order_by("pk").values()) == before


def test_rebuild_api_rejects_invalid_source_and_missing_permissions(api, variant):
    move = _rebuild_move(variant)
    before = list(m.Pin.objects.order_by("pk").values())
    url = f"{API}/variants/{variant.pk}/rebuild"
    assert jpost(api, url, {"moves": [{**move, "day": 99}]}).status_code == 400
    assert jpost(api, url, {"moves": []}).status_code == 422
    user = User.objects.create_user("no-rebuild@college.example", is_staff=True)
    _, raw = ApiToken.issue(user, "Без прав")
    assert jpost(Client(HTTP_AUTHORIZATION=f"Bearer {raw}"), url, {"moves": [move]}).status_code == 403
    assert list(m.Pin.objects.order_by("pk").values()) == before
    assert not m.SolveRun.objects.exists()


def test_rebuild_api_logging_failure_rolls_back_everything(api, variant, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("Проверка отката журнала")

    monkeypatch.setattr("api.routes.log_change", fail)
    before = list(m.Pin.objects.order_by("pk").values())
    with pytest.raises(RuntimeError, match="Проверка отката"):
        jpost(api, f"{API}/variants/{variant.pk}/rebuild", {"moves": [_rebuild_move(variant)]})
    assert list(m.Pin.objects.order_by("pk").values()) == before
    assert not m.SolveRun.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_approval_keeps_one_approved_variant(variant):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection

    from timetable.services.variants import approve_variant, load_variant

    if connection.vendor != "postgresql":
        pytest.skip("Проверка блокировок PostgreSQL")
    p, sched = load_variant(variant)
    other = save_variant(variant.semester, p, sched, "Второй")
    ready = Barrier(2)

    def approve(pk):
        close_old_connections()
        try:
            v = m.ScheduleVariant.objects.get(pk=pk)
            ready.wait(timeout=10)
            approve_variant(v)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(approve, [variant.pk, other.pk]))
    assert variant.semester.variants.filter(status="approved").count() == 1


def test_docs_require_staff(dispatcher):
    assert Client().get(f"{API}/docs").status_code == 302  # на вход в админку
    c = Client()
    c.force_login(dispatcher)
    assert c.get(f"{API}/docs").status_code == 200
    assert c.get(f"{API}/openapi.json").status_code == 200


def test_visit_allowance_contract(api, synthetic):
    sem = synthetic[0]
    sem.teacher_min_per_day_hard = True
    sem.teacher_min_per_day = 2
    sem.save()
    path = f"{API}/semesters/{sem.pk}"
    teacher = api.get(path + "/teachers").json()[0]["id"]
    rule = {"teacher_id": str(teacher), "from_week": 13, "minimum": 1}
    for bad in [
        {"forbidden": True},
        {"visit_allowance": {**rule, "minimum": 0}},
        {"visit_allowance": {**rule, "pins": False}},
    ]:
        assert jpost(api, path + "/runs", bad).status_code == 422
    body = {"visit_allowance": rule}
    limited = User.objects.create_user("viewer@college.example", "example", is_staff=True)
    _, raw = ApiToken.issue(limited, "limited")
    viewer = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert jpost(viewer, path + "/runs", body).status_code == 403
    assert jpost(api, path + "/runs", {"visit_allowance": {**rule, "teacher_id": "9999999"}}).status_code == 400
    assert not sem.runs.exists()
    result = jpost(api, path + "/runs", body)
    assert result.status_code == 201, result.content
    run = result.json()
    assert api.get(f"{API}/runs/{run['id']}").json()["visit_allowance"] == rule
    assert run["reference_variant_id"] is None
    jpost(api, f"{API}/runs/{run['id']}/cancel")
    assert jpost(api, path + "/runs", {}).json()["visit_allowance"] is None


@pytest.mark.django_db(transaction=True)
def test_allowance_worker_and_human_approval(api, dispatcher, monkeypatch, capsys, local_transport):
    import json
    from pathlib import Path

    from mcp_server.client import ApiClient
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from scheduler.validator import validate
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem
    from timetable.services.variants import load_variant

    p = tiny()
    p.policy.teacher_min_per_day_hard = True
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "long")
    sem, ids = import_problem(p, "Проверка")
    rule = {"teacher_id": str(ids.teachers["t1"]), "from_week": 13, "minimum": 1}
    url = f"{API}/semesters/{sem.pk}/runs"
    body = {"visit_allowance": rule, "variants": 1, "time_limit_s": 10}
    run = jpost(api, url, body).json()
    call_command("solve_worker", "--once")
    result = api.get(f"{API}/runs/{run['id']}").json()
    assert result["status"] == "done", result["message"]
    vid = result["variant_ids"][0]
    assert {d["week"] for d in result["departures"][str(vid)]} == {13, 14}
    problem, sched = load_variant(m.ScheduleVariant.objects.get(pk=vid))
    original = result["departures"][str(vid)]
    check_url = f"/variants/{vid}/check"
    first, second = sched.assignments
    moves = [
        dict(
            item_id=int(a.item_id),
            day=1,
            pair=int(a.slot_id.split("-")[1]),
            to_day=1,
            to_pair=int(b.slot_id.split("-")[1]),
        )
        for a, b in ((first, second), (second, first))
    ]
    preview = jpost(api, API + check_url, {"moves": moves}).json()
    assert preview["ok"]
    expected = json.loads(
        (Path(__file__).parents[1] / "frontend/src/departure-contract.json").read_text(encoding="utf-8")
    )
    teacher = problem.teacher_by_id[rule["teacher_id"]]
    new_slot = second.slot_id if first.slot_id in original[0]["slots"] else first.slot_id
    assert preview["departures"] == [
        dict(expected, teacher_id=teacher.id, name=teacher.name, slots=[new_slot], week=week) for week in (13, 14)
    ]
    assert api.get(f"{API}/runs/{run['id']}").json()["departures"][str(vid)] == original
    assert validate(problem, sched).ok
    problem.visit_allowance = None
    assert not validate(problem, sched).ok
    approve = f"{API}/variants/{vid}/approve"
    assert jpost(api, approve).status_code == 403
    client = Client()
    client.force_login(dispatcher)
    assert jpost(client, approve).status_code == 200

    # Утверждение не делает уступку постоянной и не выбирает эталон автоматически.
    _, token = ApiToken.issue(dispatcher, "CLI")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    flags = ["--server", local_transport, "--json"]
    capsys.readouterr()
    assert main([*flags, "departures", str(vid), "--moves", json.dumps(moves)]) == 0
    assert json.loads(capsys.readouterr().out) == preview
    assert main([*flags[:-1], "departures", str(vid), "--moves", json.dumps(moves)]) == 0
    assert capsys.readouterr().out.strip() == tools["departure_report"](vid, moves)
    assert "offset=1" in tools["departure_report"](vid, moves, limit=1)
    start = [*flags, "start", str(sem.pk), "--variants", "1", "--seconds", "10"]
    capsys.readouterr()
    for reference in (None, vid):
        assert main(start + (["--reference", str(reference)] if reference else [])) == 0
        queued = json.loads(capsys.readouterr().out)
        assert queued["reference_variant_id"] == reference
        assert queued["visit_allowance"] is None
        call_command("solve_worker", "--once")
        capsys.readouterr()
        assert main([*flags, "status", str(queued["id"])]) == 3
        failed = json.loads(capsys.readouterr().out)
        assert failed["solver_status"] == "precheck_failed"
        assert failed["reference_variant_id"] == reference
        assert failed["variant_ids"] == []
        summary = tools["run_status"](queued["id"])
        assert (f"От варианта {vid}" if reference else "Новый расчёт") in summary
    assert client.get(f"{API}/runs/{run['id']}").json() == result


def test_cli_mcp_roundtrip(dispatcher, synthetic, monkeypatch, capsys, local_transport):
    import json

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools

    sem = synthetic[0]
    sem.teacher_min_per_day_hard = True
    sem.teacher_min_per_day = 2
    sem.save()
    teacher = m.Teacher.objects.filter(items__semester=sem).first()
    _, token = ApiToken.issue(dispatcher, "CLI")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    server = local_transport
    tools = {t.name: t.fn for t in make_tools(ApiClient(server, token))}
    flags = ["--server", server, "--json"]
    start = [*flags, "start", str(sem.pk), "--teacher", str(teacher.pk), "--from-week"]
    capsys.readouterr()
    assert main([*start, "2"]) == 1
    assert "error" in json.loads(capsys.readouterr().err)
    with pytest.raises(ApiError):
        tools["start_calculation"](sem.pk, teacher.pk, 2)
    assert not sem.runs.exists()
    assert main([*start, "13"]) == 0
    run = json.loads(capsys.readouterr().out)
    assert "с недели 13" in tools["run_status"](run["id"])
    tools["stop_run"](run["id"])
    tools["start_calculation"](sem.pk, teacher.pk, 13)
    second = sem.runs.get(status="queued")
    assert main([*flags, "status", str(second.pk)]) == 0
    result = json.loads(capsys.readouterr().out)
    for key in ("visit_allowance", "reference_variant_id", "variants_requested", "time_limit_s"):
        assert result[key] == run[key]


@pytest.mark.django_db(transaction=True)
def test_four_interface_contract(api, dispatcher, monkeypatch, capsys, local_transport):
    """React проверяет этот же запрос и отчёт в App.test.tsx. Здесь выполняем запрос с сессией."""
    import json
    from pathlib import Path

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from scheduler.domain import Pin, Week
    from scheduler.serialization import problem_to_dict
    from scheduler.validator import validate
    from tests.helpers import add_item, tiny
    from timetable.services.problem import build_problem, import_problem
    from timetable.services.variants import load_variant

    contract = json.loads((Path(__file__).parents[1] / "frontend/src/visit-contract.json").read_text(encoding="utf-8"))
    p = tiny(rooms=1)
    p.policy.teacher_min_per_day_hard = True
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "long")
    p.pins = [Pin("long", Week.BOTH, "1-1", "r1"), Pin("short", Week.BOTH, "1-2", "r1")]
    sem, ids = import_problem(p, "Контракт")
    source = problem_to_dict(build_problem(sem))
    teacher = ids.teachers["t1"]
    body = contract["request"]
    body["visit_allowance"]["teacher_id"] = str(teacher)
    expected = [{**entry, "teacher_id": str(teacher)} for entry in contract["departures"]]
    path = f"{API}/semesters/{sem.pk}/runs"
    session = Client()
    session.force_login(dispatcher)
    _, token = ApiToken.issue(dispatcher, "Клиенты")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    server = local_transport
    tools = {t.name: t.fn for t in make_tools(ApiClient(server, token))}
    flags = ["--server", server, "--json"]
    cli = [*flags, "start", str(sem.pk), "--teacher", str(teacher), "--seconds", "10", "--variants", "1", "--from-week"]
    bad = contract["invalidWeek"]
    for client in (session, api):
        invalid = {**body, "visit_allowance": {**body["visit_allowance"], "from_week": bad}}
        assert jpost(client, path, invalid).status_code == 422
    with pytest.raises(ApiError):
        tools["start_calculation"](sem.pk, teacher, bad)
    assert main([*cli, str(bad)]) == 1
    assert not sem.runs.exists()
    scores = []
    for channel in ("session", "api", "cli", "mcp"):
        if channel == "mcp":
            tools["start_calculation"](sem.pk, teacher, 13, time_limit_s=10, variants=1)
        elif channel == "cli":
            assert main([*cli, "13"]) == 0
        else:
            assert jpost(session if channel == "session" else api, path, body).status_code == 201
        run = sem.runs.get(status="queued")
        call_command("solve_worker", "--once")
        capsys.readouterr()
        assert main([*flags, "status", str(run.pk)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert session.get(f"{API}/runs/{run.pk}").json() == result
        assert api.get(f"{API}/runs/{run.pk}").json() == result
        assert result["visit_allowance"] == body["visit_allowance"]
        assert result["variants_requested"] == 1 and result["time_limit_s"] == 10
        assert result["reference_variant_id"] is None
        (vid,) = result["variant_ids"]
        assert result["departures"] == {str(vid): expected}
        summary = tools["run_status"](run.pk)
        assert "Неделя 13" in summary and "Неделя 14" in summary
        problem, schedule = load_variant(sem.variants.get(pk=vid))
        report = validate(problem, schedule)
        assert report.ok and report.departures == expected
        assert report.total == result["variant_scores"][str(vid)] == contract["score"]
        assert f"штраф {report.total}" in summary
        scores.append(report.total)
        assert problem_to_dict(build_problem(sem)) == source
    assert len(set(scores)) == 1
    strict = jpost(api, path, {"time_limit_s": 10, "variants": 1}).json()
    call_command("solve_worker", "--once")
    result = api.get(f"{API}/runs/{strict['id']}").json()
    assert result["solver_status"] == "precheck_failed" and result["variant_ids"] == []
    assert "неделя 13" in result["message"]


def test_run_rejects_protected_rules_before_enqueue(api, synthetic):
    from scheduler.constraints import CONSTRAINTS

    sem = synthetic[0]
    url = f"{API}/semesters/{sem.pk}/runs"
    for name, rule in CONSTRAINTS.items():
        if rule.max_deviation:
            continue
        assert jpost(api, url, {name: False}).status_code == 422
        invalid = {"teacher_id": "1", "from_week": 13, name: False}
        assert jpost(api, url, {"visit_allowance": invalid}).status_code == 422
    assert not sem.runs.exists()


@pytest.mark.django_db(transaction=True)
def test_teacher_rules_lookup_matches_session_cli_and_mcp(api, dispatcher, local_transport, monkeypatch, capsys):
    import json
    from pathlib import Path

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny(days=[1, 2, 3, 4, 5])
    p.teachers[0].minimum_mode, p.teachers[0].onsite_minimum = "hard", 2
    add_item(p, "math")
    sem, ids = import_problem(p, "Пределы")
    tid = ids.teachers["t1"]
    url = f"{API}/semesters/{sem.pk}/teachers/{tid}/rules"
    session = Client()
    session.force_login(dispatcher)
    data = session.get(url).json()
    assert data == api.get(url).json()
    contract = json.loads((Path(__file__).parents[1] / "frontend/src/rules-contract.json").read_text(encoding="utf-8"))
    assert data == dict(contract, teacher_id=str(tid), name=p.teachers[0].name)
    _, token = ApiToken.issue(dispatcher, "CLI")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    command = ["teacher-rules", str(sem.pk), str(tid)]
    flags = ["--server", local_transport]
    capsys.readouterr()
    assert main([*flags, "--json", *command]) == 0
    assert json.loads(capsys.readouterr().out) == data
    assert main([*flags, *command]) == 0
    assert capsys.readouterr().out.strip() == tools["teacher_rules"](sem.pk, tid)
    m.TeacherGapDecision.objects.create(
        semester=sem,
        teacher_id=tid,
        author=dispatcher,
        reason="private audit note",
        granted=True,
        minutes=110,
        max_minutes=120,
        per_day=1,
        per_week=2,
    )
    updated = api.get(url).json()
    assert updated["gap_rule"] == "teacher_gap_extension"
    assert updated["consent_ceiling"] == {"minutes": 120, "per_day": 1, "per_week": 2}
    assert "private audit note" not in json.dumps(updated)
    assert "Согласовано — до 120 мин" in tools["teacher_rules"](sem.pk, tid)
    m.TeacherAvailability.objects.filter(semester=sem).update(forbid_allowances=True)
    denied = api.get(url).json()
    assert denied["forbidden"] and denied["draft_maximum"] is None
    assert denied["bounds"][0]["max_deviation"] == 0
    assert "Личный запрет" in tools["teacher_rules"](sem.pk, tid)
    assert api.get(url.replace(f"/teachers/{tid}/", "/teachers/999999/")).status_code == 404
    viewer = User.objects.create_user("viewer40@example.com", "pass", is_staff=True)
    session.force_login(viewer)
    assert session.get(url).status_code == 403
    _, limited = ApiToken.issue(viewer, "limited")
    monkeypatch.setenv("RASPISANIE_TOKEN", limited)
    assert main([*flags, *command]) == 1
    restricted = {t.name: t.fn for t in make_tools(ApiClient(local_transport, limited))}
    with pytest.raises(ApiError):
        restricted["teacher_rules"](sem.pk, tid)
    assert not sem.runs.exists() and not sem.scenarios.exists()


# solve_worker закрывает устаревшие соединения, поэтому запускаем его вне обёртки atomic теста.
@pytest.mark.django_db(transaction=True)
def test_scenario_snapshot(api):
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem
    from timetable.services.variants import load_variant

    p = tiny()
    p.policy.teacher_min_per_day_hard = True
    add_item(p, "short", teaching_weeks=8)
    add_item(p, "long")
    sem, ids = import_problem(p, "Семестр")
    path = f"{API}/semesters/{sem.pk}/scenarios"
    rule = {"teacher_id": str(ids.teachers["t1"]), "from_week": 9}
    preset = m.WeightPreset.objects.create(name="До правки", weights={"teacher_min_day": 42})
    original = jpost(
        api, path, {"name": "Строгий", "options": {"variants": 1, "time_limit_s": 10, "preset_id": preset.pk}}
    ).json()
    copy = jpost(api, path, {"parent_id": original["id"], "name": "Копия", "options": {"visit_allowance": rule}}).json()
    assert copy["options"]["variants"] == 1
    url = f"{API}/scenarios/{copy['id']}"
    run = jpost(api, url + "/runs").json()
    assert run["scenario_revision"] == 1
    queued = sem.runs.get(pk=run["id"])
    assert queued.input_snapshot["profile"]["weights"]["teacher_min_day"] == 42
    assert queued.visit_allowance == {**rule, "minimum": 1}
    preset.name = "После правки"
    preset.weights = {}
    preset.save()
    assert jpost(api, url + "/runs").status_code == 409
    assert api.patch(url, {"options": {"visit_allowance": None}}, content_type="application/json").status_code == 200
    sem.teacher_min_per_day_hard = False
    sem.save()
    call_command("solve_worker", "--once")
    history = api.get(url).json()
    assert history["source_changed"] and history["changed_run_ids"] == [run["id"]]
    assert history["revision"] == 2 and history["options"]["visit_allowance"] is None
    (old,) = history["runs"]
    assert old["status"] == "done", old["message"]
    assert old["solver_version"] and old["visit_allowance"]["from_week"] == 9
    variant = sem.variants.get(pk=old["variant_ids"][0])
    assert variant.params["profile"] == "До правки"
    problem, _ = load_variant(variant)
    assert problem.policy.teacher_min_per_day_hard
    assert api.get(f"{API}/scenarios/{original['id']}").json()["runs"] == []
    assert jpost(api, url + "/runs").json()["scenario_revision"] == 2
    assert api.get(url).json()["changed_run_ids"] == [run["id"]]


@pytest.mark.django_db(transaction=True)
def test_scenario_interfaces(api, dispatcher, local_transport, monkeypatch, capsys):
    import json

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny()
    p.policy.teacher_min_per_day_hard = True
    add_item(p, "short", teaching_weeks=8)
    add_item(p, "long")
    sem, ids = import_problem(p, "Осень")
    teacher = str(ids.teachers["t1"])
    _, token = ApiToken.issue(dispatcher, "Сценарии")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    flags = ["--server", local_transport, "--json"]
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    session = Client()
    session.force_login(dispatcher)
    path = f"{API}/semesters/{sem.pk}/scenarios"
    strict = jpost(session, path, {"name": "Строгий", "options": {"variants": 1, "time_limit_s": 10}}).json()
    capsys.readouterr()
    args = [
        *flags,
        "scenario-create",
        str(sem.pk),
        "--name",
        "Опыт",
        "--parent",
        str(strict["id"]),
        "--teacher",
        teacher,
        "--from-week",
    ]
    assert main([*args, "2"]) == 1
    assert main([*args, "9"]) == 0
    copy = json.loads(capsys.readouterr().out)
    sid = copy["id"]
    assert copy["parent_id"] == strict["id"]
    assert copy["options"]["variants"] == 1
    assert "Опыт" in tools["scenarios"](sem.pk)
    with pytest.raises(ApiError):
        tools["edit_scenario"](sid, options={"visit_allowance": {"teacher_id": teacher, "from_week": 2}})
    assert "редакция 2" in tools["edit_scenario"](sid, options={"seed": 17})
    assert "Расчёт" in tools["run_scenario"](sid)
    call_command("solve_worker", "--once")
    capsys.readouterr()
    assert main([*flags, "scenario-show", str(sid)]) == 0
    result = json.loads(capsys.readouterr().out)
    url = f"{API}/scenarios/{sid}"
    assert result == session.get(url).json() == api.get(url).json()
    (run,) = result["runs"]
    assert run["seed"] == 17 and run["status"] == "done"
    assert "Неделя 9" in tools["scenario_history"](sid)
    rules = [{"rule": "teacher_min_day", "teacher_id": teacher, "from_week": 9}]
    edit = [*flags, "scenario-edit", str(sid)]
    original = api.get(url).json()["options"]
    assert main([*edit, "--teacher-allowances", json.dumps(rules)]) == 0
    scoped = api.get(url).json()["options"]
    assert scoped["visit_allowance"] is None and scoped["teacher_allowances"]
    assert main([*edit, "--teacher", teacher, "--from-week", "9"]) == 0
    assert api.get(url).json()["options"] == original
    body = {"options": {"visit_allowance": None, "teacher_allowances": rules}}
    direct = api.patch(url, body, content_type="application/json")
    assert direct.status_code == 200 and direct.json()["options"] == scoped
    assert main([*flags, "scenario-edit", str(sid), "--strict"]) == 0
    assert api.get(url).json()["options"]["teacher_allowances"] == []
    assert api.get(url).json()["options"]["visit_allowance"] is None
    limited = User.objects.create_user("viewer37@example.com", "pass", is_staff=True)
    _, raw = ApiToken.issue(limited, "limited")
    viewer = Client(HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert viewer.get(url).status_code == 403
    assert jpost(viewer, url + "/runs").status_code == 403
    assert jpost(api, path, {"name": " ", "options": {}}).status_code == 422
    assert sem.scenarios.count() == 2
    assert main([*flags, "scenario-run", str(sid)]) == 0
    call_command("solve_worker", "--once")
    failed, previous = api.get(url).json()["runs"]
    assert failed["solver_status"] == "precheck_failed"
    assert previous == run
    assert "не построено" in tools["scenario_history"](sid)


def test_scenario_reference_and_isolation(api, variant):
    sem = variant.semester
    path = f"{API}/semesters/{sem.pk}/scenarios"
    other = create_semester("Другой", dt.date(2027, 2, 1))
    other_path = f"{API}/semesters/{other.pk}/scenarios"
    body = {"name": "Эталон", "options": {"reference_variant_id": variant.pk}}
    obj = jpost(api, path, body).json()
    assert jpost(api, other_path, {"name": "Чужой", "parent_id": obj["id"]}).status_code == 404
    assert jpost(api, other_path, body).status_code == 400
    assert not other.scenarios.exists()
    assert jpost(api, path, {"name": "Запрет", "options": {"pins": False}}).status_code == 422
    url = f"{API}/scenarios/{obj['id']}"
    assert not api.get(url).json()["source_changed"]
    assert jpost(api, url + "/runs").status_code == 201
    run = sem.runs.get(scenario_id=obj["id"])
    assert run.input_snapshot["reference"]["schedule"]["assignments"]
    assert run.reference_id == variant.pk
    assert api.get(f"{API}/variants/{variant.pk}").status_code == 200


def test_rebuild_rejects_joint_merge_pins_before_enqueue(api, monkeypatch):
    from scheduler.domain import Assignment, Schedule, Week
    from tests.test_merge_pairs import candidates
    from timetable.services import rebuild
    from timetable.services.problem import build_problem, import_problem

    p = candidates(slots=3)
    sem, ids = import_problem(p, "Перенос двух групп")
    schedule = Schedule([Assignment(it.id, Week.BOTH, "1-2" if it.id == "i3" else "1-1", "r1") for it in p.items])
    variant = save_variant(sem, build_problem(sem), ids.schedule(schedule), "Исходный")
    url = f"{API}/variants/{variant.pk}"
    moves = [dict(item_id=ids.items[i], day=1, pair=1, to_day=1, to_pair=3) for i in ("i1", "i2")]
    report = jpost(api, url + "/check", {"moves": moves}).json()
    assert not report["ok"]
    conflicts = [v for v in report["hard"] if v["code"] == "merge_pin"]
    assert {v["week"] for v in conflicts} == {"odd", "even"}
    for violation in conflicts:
        assert violation["slot"] == "1-3"
        assert set(violation["items"]) == {ids.items["i1"], ids.items["i2"]}
    with monkeypatch.context() as patch:
        patch.setattr(rebuild, "enqueue", lambda *a, **kw: pytest.fail("Запуск не должен создаваться"))
        response = jpost(api, url + "/rebuild", {"moves": moves})
    assert response.status_code == 400
    assert response.json()["detail"] == conflicts[0]["message"]
    assert not sem.runs.exists() and not m.Pin.objects.exists()
    assert jpost(api, url + "/check", {"moves": []}).json()["ok"]
    # Одиночный перенос по-прежнему закрепляет только выбранную строку.
    assert jpost(api, url + "/rebuild", {"moves": moves[:1]}).status_code == 201
    assert m.Pin.objects.get().item_id == ids.items["i1"]


def test_merge_pins_respect_week_parity_and_replaced_pins():
    from scheduler.domain import Merge, Pin, Week
    from tests.helpers import add_item, tiny
    from timetable.services.rebuild import LessonMove, merge_move_conflicts

    p = tiny(n_groups=2)
    add_item(p, "1")
    add_item(p, "2", groups=["g2"])
    p.merges = [Merge("m", ["1", "2"])]
    p.pins = [Pin("1", Week.BOTH, "1-1")]
    move = LessonMove(1, Week.ODD, "1-1", "1-2")
    other = LessonMove(2, Week.ODD, "1-3", "1-1")
    assert not merge_move_conflicts(p, [move, other])
    (violation,) = merge_move_conflicts(p, [move, LessonMove(2, Week.BOTH, "1-3", "1-1")])
    assert (violation.week, violation.slot) == ("even", "1-1")
    assert not merge_move_conflicts(p, [move, LessonMove(2, Week.EVEN, "1-3", "1-2")])


@pytest.mark.django_db(transaction=True)
def test_fixed_stream_move_stays_together(api):
    from scheduler.domain import Assignment, Schedule, Week
    from tests.helpers import add_item, tiny
    from timetable.services.problem import build_problem, import_problem

    p = tiny(n_groups=3, rooms=1, room_cap=60)
    add_item(p, "stream", groups=["g1", "g2", "g3"])
    sem, ids = import_problem(p, "Постоянный поток")
    schedule = Schedule([Assignment("stream", Week.BOTH, "1-1", "r1")])
    variant = save_variant(sem, build_problem(sem), ids.schedule(schedule), "Исходный")
    url = f"{API}/variants/{variant.pk}"
    body = {"moves": [dict(item_id=ids.items["stream"], day=1, pair=1, to_day=1, to_pair=3)]}
    assert jpost(api, url + "/check", body).json()["ok"]
    assert jpost(api, url + "/rebuild", body).status_code == 201
    call_command("solve_worker", "--once")
    run = sem.runs.get()
    assert run.status == "done"
    lesson = run.variants.get().assignments.get()
    assert (lesson.day, lesson.pair, lesson.item_id) == (1, 3, ids.items["stream"])
    assert lesson.item.groups.count() == 3


@pytest.mark.django_db(transaction=True)
def test_merge_pair_interfaces(api, dispatcher, monkeypatch, capsys, local_transport):
    import json

    from mcp_server.client import ApiClient
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from scheduler.domain import Merge, Pin, Week
    from scheduler.reports import teacher_hours
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem
    from timetable.services.variants import load_variant

    p = tiny(days=[1, 2, 3, 4, 5], n_groups=3, rooms=1, room_cap=60)
    for i in range(1, 4):
        add_item(p, f"i{i}", groups=[f"g{i}"])
    p.merges = [Merge("m", ["i1", "i2", "i3"])]
    p.teachers[0].prefs = {s.id: -2 for s in p.slots if s.day != 1 or s.pair > 2}
    p.pins = [Pin("i3", Week.BOTH, "1-2")]
    sem, ids = import_problem(p, "Две группы из трёх")
    session = Client()
    session.force_login(dispatcher)
    _, token = ApiToken.issue(dispatcher, "CLI")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    flags = ["--server", local_transport, "--json"]
    opts = {"workers": 1, "time_limit_s": 10, "variants": 1}
    for channel in ("session", "api", "cli", "mcp"):
        if channel == "mcp":
            tools["start_calculation"](sem.pk, **opts)
        elif channel == "cli":
            assert main([*flags, "start", str(sem.pk), "--workers", "1", "--seconds", "10", "--variants", "1"]) == 0
        else:
            client = session if channel == "session" else api
            assert jpost(client, f"{API}/semesters/{sem.pk}/runs", opts).status_code == 201
        run = sem.runs.get(status="queued")
        call_command("solve_worker", "--once")
        capsys.readouterr()
        assert main([*flags, "status", str(run.pk)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result == session.get(f"{API}/runs/{run.pk}").json()
        (vid,) = result["variant_ids"]
        path = f"{API}/variants/{vid}"
        for group, shared in (("g1", True), ("g2", True), ("g3", False)):
            key = str(ids.groups[group])
            grid = api.get(f"{path}/grid?by=group&key={key}&week=odd").json()
            (entry,) = [e for row in grid["rows"] for cell in row["cells"] for e in cell]
            assert ("поток" in entry["marks"]) == shared
            assert ("поток" in tools["schedule"](vid, "group", key)) == shared
        move = dict(item_id=ids.items["i3"], day=1, pair=2, to_day=1, to_pair=1)
        report = jpost(session, f"{path}/check", {"moves": [move]}).json()
        assert "merge_size" in {v["code"] for v in report["hard"]}
        assert "только две группы" in tools["check_move"](vid, **move)
        problem, schedule = load_variant(sem.variants.get(pk=vid))
        row = teacher_hours(problem, schedule)[0]
        assert (row.hours_actual, row.hours_tabel) == (8, 12)


@pytest.mark.django_db(transaction=True)
def test_scoped_teacher_interfaces(api, dispatcher, monkeypatch, capsys, local_transport):
    import json
    from pathlib import Path

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from scheduler.validator import validate
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem
    from timetable.services.variants import load_variant

    p = tiny()
    p.teachers[0].minimum_mode = "hard"
    p.teachers[0].onsite_minimum = 2
    p.disciplines[0].department = "Кино"
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "long", online=True, teacher_in_room=True)
    sem, ids = import_problem(p, "Контроль пределов")
    teacher = str(ids.teachers["t1"])
    rule = json.loads((Path(__file__).parents[1] / "frontend/src/teacher-contract.json").read_text(encoding="utf-8"))
    rule["teacher_id"] = teacher
    session = Client()
    session.force_login(dispatcher)
    _, token = ApiToken.issue(dispatcher, "CLI")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    flags = ["--server", local_transport, "--json"]
    path = f"{API}/semesters/{sem.pk}"
    catalog = api.get(f"{path}/teachers/{teacher}/rules").json()
    bound = next(b for b in catalog["bounds"] if b["rule"] == rule["rule"])
    assert rule["department"] in catalog["departments"] and rule["day"] in bound["days"]
    assert bound["baseline"] - rule["deviation"] == bound["limit"] == 1
    opts = {"variants": 1, "time_limit_s": 10, "teacher_allowances": [rule]}
    cmd = [*flags, "start", str(sem.pk), "--seconds", "10", "--variants", "1", "--teacher-allowances"]
    invalid = [{**rule, "to_week": 12}]
    for client in (session, api):
        assert jpost(client, path + "/runs", {"teacher_allowances": invalid}).status_code == 400
        assert jpost(client, path + "/runs", {"teacher_allowances": [{**rule, "rule": "pins"}]}).status_code == 422
    with pytest.raises(ApiError):
        tools["start_calculation"](sem.pk, teacher_allowances=invalid)
    assert main([*cmd, json.dumps(invalid)]) == 1
    assert not sem.runs.exists()
    response = jpost(session, path + "/scenarios", {"name": "Индивидуальный", "options": opts})
    assert response.status_code == 201, response.json()
    scenario = response.json()
    assert scenario["options"]["teacher_allowances"] == [rule]
    reports = []
    for channel in ("session", "api", "cli", "mcp", "scenario"):
        if channel == "scenario":
            tools["run_scenario"](scenario["id"])
        elif channel == "mcp":
            tools["start_calculation"](sem.pk, **opts)
        elif channel == "cli":
            assert main([*cmd, json.dumps([rule])]) == 0
        else:
            assert jpost(session if channel == "session" else api, path + "/runs", opts).status_code == 201
        run = sem.runs.get(status="queued")
        call_command("solve_worker", "--once")
        capsys.readouterr()
        assert main([*flags, "status", str(run.pk)]) == 0
        result = json.loads(capsys.readouterr().out)
        assert session.get(f"{API}/runs/{run.pk}").json() == result
        assert result["teacher_allowances"] == [rule]
        (vid,) = result["variant_ids"]
        entries = result["departures"][str(vid)]
        assert [x["week"] for x in entries] == [13, 14]
        assert all(d["rule"] == "teacher_min_day" and d["actual"] == 1 for d in entries)
        preview = jpost(session, f"{API}/variants/{vid}/check", {"moves": []}).json()
        assert preview["ok"]
        assert [row["week"] for row in preview["departures"]] == [13, 14]
        assert all(row["status"] == "allowed" and row["limit"] == 1 for row in preview["departures"])
        problem, schedule = load_variant(sem.variants.get(pk=vid))
        report = validate(problem, schedule)
        assert report.ok and report.departures == entries
        reports.append(report.total)
        assert "Неделя 13" in tools["run_status"](run.pk)
        assert jpost(api, f"{API}/variants/{vid}/approve").status_code == 403
    assert len(set(reports)) == 1
    assert main([*flags, "scenario-edit", str(scenario["id"]), "--strict"]) == 0
    strict = jpost(api, f"{API}/scenarios/{scenario['id']}/runs").json()
    call_command("solve_worker", "--once")
    assert sem.runs.get(pk=strict["id"]).solver_status == "precheck_failed"
    m.TeacherAvailability.objects.filter(semester=sem).update(forbid_allowances=True)
    assert jpost(api, path + "/runs", opts).status_code == 400


def test_scenario_digest_before_teacher_allowances():
    import hashlib
    import json

    from scheduler.serialization import problem_to_dict
    from tests.helpers import tiny
    from timetable.services.scenarios import digest

    p = tiny()
    source = problem_to_dict(p)
    old = problem_to_dict(p)
    old["problem"].pop("gap_limits")
    old["problem"].pop("teacher_allowances")
    for t in old["problem"]["teachers"]:
        t.pop("forbid_allowances")
    for d in old["problem"]["disciplines"]:
        d.pop("department")
    assert digest(source) == hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()
    assert source == problem_to_dict(p)
    p.teachers[0].forbid_allowances = True
    assert digest(source) != digest(problem_to_dict(p))


def test_gap_clients(variant, dispatcher, monkeypatch, capsys, local_transport):
    import json

    from mcp_server.client import ApiClient
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools

    _, token = ApiToken.issue(dispatcher, "CLI")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    client = ApiClient(local_transport, token)
    rows = client.post(f"/variants/{variant.pk}/check", {"moves": []})["gaps"]
    assert rows and all(g["minutes"] > 0 for g in rows)
    capsys.readouterr()
    assert main(["--server", local_transport, "--json", "gaps", str(variant.pk)]) == 0
    assert json.loads(capsys.readouterr().out) == rows
    tools = {t.name: t.fn for t in make_tools(client)}
    assert f"{rows[0]['minutes']} мин" in tools["gap_report"](variant.pk)


def test_gap_permission_requires_saved_scenario(api):
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny()
    add_item(p, "lesson")
    sem, ids = import_problem(p, "Draft")
    path = f"{API}/semesters/{sem.pk}"
    rule = dict(rule="teacher_gap_draft", teacher_id=str(ids.teachers["t1"]), minutes=140, per_day=1, per_week=2)
    options = dict(teacher_allowances=[rule])
    assert jpost(api, path + "/runs", options).status_code == 400
    url = path + "/scenarios"
    bad = dict(name="bad", options=dict(teacher_allowances=[{**rule, "minutes": 0}]))
    assert jpost(api, url, bad).status_code == 422
    response = jpost(api, url, dict(name="Draft", options=options))
    assert response.status_code == 201
    scenario = response.json()
    assert scenario["options"]["teacher_allowances"][0]["minutes"] == 140
    started = jpost(api, f"{API}/scenarios/{scenario['id']}/runs")
    assert started.status_code == 201
    assert started.json()["teacher_allowances"][0]["per_week"] == 2


def test_live_gap_contract_across_clients(dispatcher, monkeypatch, capsys, local_transport):
    import json
    from pathlib import Path

    from mcp_server.client import ApiClient
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from scheduler.domain import Assignment, Schedule, Week
    from tests.helpers import add_item, tiny
    from timetable.services.problem import build_problem, import_problem

    p = tiny()
    rows = []
    for pair in ("2", "4", "6"):
        add_item(p, pair)
        rows.append(Assignment(pair, Week.BOTH, f"1-{pair}", "r1"))
    sem, ids = import_problem(p, "Gap report")
    variant = save_variant(sem, build_problem(sem), ids.schedule(Schedule(rows)), "Test")
    _, token = ApiToken.issue(dispatcher, "CLI")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    client = ApiClient(local_transport, token)
    tools = {t.name: t.fn for t in make_tools(client)}
    url = f"/variants/{variant.pk}/check"
    args = ["--server", local_transport]
    command = ["gaps", str(variant.pk)]
    data = dict(semester=sem, teacher_id=ids.teachers["t1"], author=dispatcher, reason="private audit note")

    def check_clients(status):
        report = client.post(url, {"moves": []})
        gap_rows = [d for d in report["departures"] if d["rule"] == "teacher_gap_minutes"]
        assert gap_rows and gap_rows[0]["actual"] == 140
        assert gap_rows[0]["status"] == ("blocked" if status == "granted" else status)
        assert gap_rows[0]["reason"] in tools["departure_report"](variant.pk)
        capsys.readouterr()
        assert main([*args, "--json", *command, "--full"]) == 0
        assert json.loads(capsys.readouterr().out) == report
        assert main(args + command) == 0
        text = capsys.readouterr().out.strip()
        assert text == tools["gap_report"](variant.pk)
        assert "private audit note" not in json.dumps(report)
        assert all(g["consent"] is None for g in report["gaps"] if g["kind"] == "group")
        teachers = [g for g in report["gaps"] if g["kind"] == "teacher"]
        assert teachers and all(g["consent"]["status"] == status for g in teachers)
        return teachers[0]["consent"], text

    assert "нет согласия" in check_clients("missing")[1]
    m.TeacherGapDecision.objects.create(
        **data, granted=True, minutes=110, max_minutes=120, per_day=1, max_per_day=2, per_week=2
    )
    consent, text = check_clients("granted")
    contract = Path(__file__).parents[1] / "frontend/src/gap-consent-contract.json"
    assert consent == json.loads(contract.read_text(encoding="utf-8"))
    assert "превышение на 20" in text and "Предупреждения" in text and "Утверждение блокируют" in text
    m.TeacherGapDecision.objects.create(**data, granted=False)
    assert "согласие отозвано" in check_clients("revoked")[1]


@pytest.mark.parametrize("weights", [{"bad": 1}, *({"teacher_pref": x} for x in (-1, 10001, 1.5, True, "2", None))])
def test_bad_weights(api, synthetic, weights):
    sem = synthetic[0]
    base = f"{API}/semesters/{sem.pk}"
    options = {"weight_overrides": weights}
    for path in ("/runs", "/runs/preview"):
        assert jpost(api, base + path, options).status_code == 422
    assert jpost(api, base + "/scenarios", {"name": "Ошибка", "options": options}).status_code == 422
    assert not sem.runs.exists() and not sem.scenarios.exists()


@pytest.mark.django_db(transaction=True)
def test_weight_interfaces(api, dispatcher, local_transport, monkeypatch, capsys):
    import json

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny()
    add_item(p, "lesson")
    p.teachers[0].prefs["1-1"] = 2
    sem, _ = import_problem(p, "Веса")
    preset = m.WeightPreset.objects.create(name="А", weights={"teacher_pref": 5})
    base = f"{API}/semesters/{sem.pk}"
    weights = {"teacher_pref": 10000, "teacher_gaps": 0}
    options = {"preset_id": preset.pk, "weight_overrides": weights}
    _, token = ApiToken.issue(dispatcher, "Веса")
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    flags = ["--server", local_transport, "--json"]
    args = ["preview", str(sem.pk), "--preset-id", str(preset.pk), "--weights", json.dumps(weights)]
    expected = jpost(api, base + "/runs/preview", options).json()
    assert expected["base_weights"]["teacher_pref"] == 5
    assert expected["profile"]["weights"]["teacher_gaps"] == 0
    assert json.loads(tools["preview_calculation"](sem.pk, options)) == expected
    capsys.readouterr()
    assert main([*flags, *args]) == 0
    assert json.loads(capsys.readouterr().out) == expected
    assert not sem.runs.exists()
    tools["create_scenario"](sem.pk, "Исходный", options=options)
    original = sem.scenarios.get()
    other = m.WeightPreset.objects.create(name="Б", weights={"group_gaps": 77})
    copy = jpost(
        api,
        base + "/scenarios",
        {
            "name": "Копия",
            "parent_id": original.pk,
            "options": {"preset_id": other.pk, "time_limit_s": 10, "variants": 1, "workers": 1},
        },
    ).json()
    assert copy["options"]["weight_overrides"] == weights
    path = f"{API}/scenarios/{copy['id']}"
    reduced = {"teacher_pref": 23}
    assert main([*flags, "scenario-edit", str(copy["id"]), "--weights", json.dumps(reduced)]) == 0
    assert api.get(path).json()["options"]["weight_overrides"] == reduced
    tools["run_scenario"](copy["id"])
    snapshot = sem.runs.get().input_snapshot
    assert snapshot["profile"]["weights"]["group_gaps"] == 77
    assert snapshot["profile"]["weights"]["teacher_pref"] == 23
    assert jpatch(api, path, {"options": {"weight_overrides": {}}}).json()["options"]["weight_overrides"] == {}
    original.refresh_from_db()
    other.refresh_from_db()
    assert original.options["weight_overrides"] == weights and other.weights == {"group_gaps": 77}
    other.weights = {"teacher_pref": 0}
    other.save()
    call_command("solve_worker", "--once")
    variant = sem.variants.get()
    assert variant.breakdown["teacher_pref"] < 0
    check = jpost(api, f"{API}/variants/{variant.pk}/check").json()
    assert check["base_total"] == check["total"] == variant.total
    assert variant.params["scoring_profile"] == snapshot["profile"]
    assert variant.total == sum(snapshot["profile"]["weights"][k] * v for k, v in variant.breakdown.items())
    assert jpost(api, base + "/runs", options).status_code == 201
    assert sem.runs.get(scenario=None).input_snapshot["profile"] == expected["profile"]
    viewer = User.objects.create_user("viewer-weights@example.com", "pass", is_staff=True)
    _, denied = ApiToken.issue(viewer, "Нет прав")
    monkeypatch.setenv("RASPISANIE_TOKEN", denied)
    assert main([*flags, *args]) == 1
    with pytest.raises(ApiError):
        next(t.fn for t in make_tools(ApiClient(local_transport, denied)) if t.name == "preview_calculation")(
            sem.pk, options
        )


def test_legacy_scenario_weights(api, synthetic):
    sem = synthetic[0]
    base = f"{API}/semesters/{sem.pk}"
    jpost(api, base + "/scenarios", {"name": "До обновления"})
    legacy = sem.scenarios.get()
    del legacy.options["weight_overrides"]
    legacy.save()
    path = f"{API}/scenarios/{legacy.pk}"
    assert api.get(path).json()["options"]["weight_overrides"] == {}
    invalid = {"options": {"weight_overrides": {"group_gaps": -1}}}
    assert jpatch(api, path, invalid).status_code == 422
    legacy.refresh_from_db()
    assert legacy.revision == 1 and "weight_overrides" not in legacy.options
    assert jpost(api, path + "/runs").status_code == 201
    assert sem.runs.get().input_snapshot["profile"] == jpost(api, base + "/runs/preview").json()["profile"]


@pytest.mark.parametrize(
    "optimization",
    [
        {"mode": "other"},
        {"mode": "weighted", "lex_levels": [["group_pref"]]},
        *(
            {"mode": "lex", "lex_levels": levels}
            for levels in (
                [],
                [[]],
                [["unknown"]],
                [["room_ref"]],
                [["group_pref", "group_pref"]],
                [["group_pref"], ["group_pref"]],
            )
        ),
    ],
)
def test_bad_optimization(api, synthetic, optimization):
    sem = synthetic[0]
    base = f"{API}/semesters/{sem.pk}"
    options = {"optimization": optimization}
    for path in ("/runs", "/runs/preview"):
        assert jpost(api, base + path, options).status_code == 422
    assert jpost(api, base + "/scenarios", {"name": "Ошибка", "options": options}).status_code == 422
    assert not sem.scenarios.exists() and not sem.runs.exists()


@pytest.mark.django_db(transaction=True)
def test_optimization_interfaces(api, dispatcher, local_transport, monkeypatch, capsys):
    import json

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny()
    add_item(p, "lesson")
    p.teachers[0].prefs["1-1"] = 2
    p.courses[0].prefs["1-2"] = 2
    sem, _ = import_problem(p, "Приоритеты")
    preset = m.WeightPreset.objects.create(
        name="Сумма", mode="weighted", weights={"teacher_pref": 100, "group_pref": 1}
    )
    base = f"{API}/semesters/{sem.pk}"
    _, token = ApiToken.issue(dispatcher, "Приоритеты")
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    flags = ["--server", local_transport, "--json"]
    levels = [["group_pref"], ["teacher_pref"]]
    optimization = {"mode": "lex", "lex_levels": levels}
    options = {"optimization": optimization, "preset_id": preset.pk}
    preview = jpost(api, base + "/runs/preview", options).json()
    assert preview["base_mode"] == "weighted" and preview["profile"]["mode"] == "lex"
    assert preview["effective_levels"][0] == ["group_pref"]
    assert "teacher_gaps" in preview["effective_levels"][1]
    assert {key for level in preview["effective_levels"] for key in level} == set(preview["slot_criteria"])
    assert "room_pref" not in preview["slot_criteria"]
    assert json.loads(tools["preview_calculation"](sem.pk, options)) == preview
    capsys.readouterr()
    args = [*flags, "preview", str(sem.pk), "--preset-id", str(preset.pk), "--mode", "lex", "--levels"]
    assert main([*args, json.dumps(levels)]) == 0
    assert json.loads(capsys.readouterr().out) == preview
    assert main([*args, "[[]]"]) == 1
    with pytest.raises(ApiError):
        tools["preview_calculation"](sem.pk, {"optimization": {"mode": "lex", "lex_levels": [[]]}})
    tools["create_scenario"](sem.pk, "Агент", options={**options, "workers": 1, "variants": 1, "time_limit_s": 10})
    original = sem.scenarios.get()
    copy = jpost(api, base + "/scenarios", {"parent_id": original.pk, "name": "Копия"}).json()
    assert copy["options"]["optimization"] == optimization and not sem.runs.exists()
    path = f"{API}/scenarios/{copy['id']}"
    assert (
        jpatch(api, path, {"options": {"optimization": {"mode": "weighted", "lex_levels": levels}}}).status_code == 422
    )
    tools["run_scenario"](copy["id"])
    queued = sem.runs.get()
    assert queued.input_snapshot["profile"] == preview["profile"] and queued.scenario_revision == 1
    assert main([*flags, "scenario-edit", str(copy["id"]), "--mode", "profile"]) == 0
    assert api.get(path).json()["options"]["optimization"] is None
    preset.refresh_from_db()
    assert preset.mode == "weighted" and not preset.lex_levels
    preset.mode = "lex"
    preset.lex_levels = [["teacher_pref"], ["group_pref"]]
    preset.save()
    call_command("solve_worker", "--once")
    assert queued.variants.get().assignments.get().pair == 2
    direct = {
        "preset_id": preset.pk,
        "optimization": {"mode": "weighted"},
        "workers": 1,
        "time_limit_s": 10,
        "variants": 1,
    }
    expected = jpost(api, base + "/runs/preview", direct).json()
    assert expected["base_mode"] == "lex" and len(expected["effective_levels"]) == 1
    assert jpost(api, base + "/runs", direct).status_code == 201
    run = sem.runs.get(scenario=None)
    assert run.input_snapshot["profile"] == expected["profile"]
    call_command("solve_worker", "--once")
    assert run.variants.get().assignments.get().pair == 1
    original.refresh_from_db()
    assert original.options["optimization"] == optimization


def test_lex_inherits_preset_levels(api, synthetic):
    preset = m.WeightPreset.objects.create(name="Уровни", mode="weighted", lex_levels=[["changes"], ["group_pref"]])
    base = f"{API}/semesters/{synthetic[0].pk}"
    opts = {"preset_id": preset.pk, "optimization": {"mode": "lex"}, "weight_overrides": {"changes": 0}}
    result = jpost(api, base + "/runs/preview", opts).json()
    assert result["profile"]["lex_levels"] == preset.lex_levels
    assert result["effective_levels"][0] == ["changes"]
    assert result["profile"]["weights"]["changes"] == 0
    assert result["base_mode"] == "weighted"
    item = jpost(api, base + "/scenarios", {"name": "Приоритет", "options": opts}).json()
    path = f"{API}/scenarios/{item['id']}"
    updated = jpatch(api, path, {"options": {"optimization": {"mode": "weighted"}}}).json()
    assert updated["options"]["optimization"] == {"mode": "weighted"}
    assert updated["options"]["weight_overrides"] == {"changes": 0}


@pytest.mark.django_db(transaction=True)
def test_scope_interfaces(api, dispatcher, local_transport, monkeypatch, capsys):
    import json

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from scheduler.domain import Pin, Week
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny(n_teachers=2, n_groups=2)
    p.policy.teacher_min_per_day_hard = True
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "long")
    add_item(p, "other", teacher="t2", groups=["g2"], n=4)
    p.pins = [Pin("long", Week.BOTH, "1-1")]
    sem, ids = import_problem(p, "Область")
    one, two = str(ids.teachers["t1"]), str(ids.teachers["t2"])
    group = str(ids.groups["g1"])
    base = f"{API}/semesters/{sem.pk}"
    rule = {"rule": "teacher_min_day", "course": 1, "exclude_teacher_ids": [two], "from_week": 13}
    opts = {"teacher_allowances": [rule]}
    _, token = ApiToken.issue(dispatcher, "Область")
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    flags = ["--server", local_transport, "--json", "preview", str(sem.pk), "--teacher-allowances"]
    expected = jpost(api, base + "/runs/preview", opts).json()
    assert expected["scope"]["eligible_teacher_ids"] == [[one]]
    assert expected["scope"]["pin_count"] == 1
    assert {g["id"] for g in expected["scope"]["groups"]} == {group, str(ids.groups["g2"])}
    assert json.loads(tools["preview_calculation"](sem.pk, opts)) == expected
    capsys.readouterr()
    assert main([*flags, json.dumps([rule])]) == 0
    assert json.loads(capsys.readouterr().out) == expected
    for patch in (
        {"teacher_id": one},
        {"group_id": group},
        {"all_teachers": True},
        {"exclude_teacher_ids": [two, two]},
        {"exclude_teacher_ids": [one, two]},
        {"exclude_teacher_ids": ["999999"]},
        {"course": 0},
        {"course": 7},
    ):
        bad = [{**rule, **patch}]
        assert jpost(api, base + "/runs", {"teacher_allowances": bad}).status_code in (400, 422)
        assert main([*flags, json.dumps(bad)]) == 1
        with pytest.raises(ApiError):
            tools["preview_calculation"](sem.pk, {"teacher_allowances": bad})
    assert not sem.runs.exists()
    tools["create_scenario"](sem.pk, "Курс", options={**opts, "variants": 1, "workers": 1, "time_limit_s": 10})
    original = sem.scenarios.get()
    copy = jpost(
        api,
        base + "/scenarios",
        {
            "parent_id": original.pk,
            "name": "Группа",
            "options": {"teacher_allowances": [{"rule": "teacher_min_day", "group_id": group, "from_week": 13}]},
        },
    ).json()
    tools["run_scenario"](copy["id"])
    run = sem.runs.get()
    assert run.teacher_allowances[0]["group_id"] == group
    call_command("solve_worker", "--once")
    variant = run.variants.get()
    assert {d["teacher_id"] for d in variant.params["departures"]} == {one}
    preview = jpost(api, base + "/runs/preview", {**opts, "reference_variant_id": variant.pk}).json()
    assert preview["scope"]["reference_name"] == variant.name
    assert preview["scope"]["pin_count"] == 1
    original.refresh_from_db()
    assert original.options["teacher_allowances"][0]["exclude_teacher_ids"] == [two]
    assert sem.runs.count() == 1


def test_scope_preview_respects_read_permissions(synthetic):
    from django.contrib.auth.models import Permission

    user = User.objects.create_user("run-only@example.com", "pass", is_staff=True)
    user.user_permissions.set(Permission.objects.filter(codename__in=["add_solverun", "view_solverun"]))
    client = Client()
    client.force_login(user)
    assert jpost(client, f"{API}/semesters/{synthetic[0].pk}/runs/preview").json()["scope"] is None


def test_room_rules_across_clients_and_moves(api, dispatcher, local_transport, monkeypatch, capsys):
    import json

    from mcp_server.client import ApiClient, ApiError
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from scheduler.domain import Assignment, Schedule, Week
    from tests.helpers import add_item, tiny
    from timetable.services.problem import build_problem, import_problem

    p = tiny()
    p.rooms[1].equipment = ["pc"]
    p.disciplines[0].department = "ПиУП"
    add_item(p, "x")
    sem, ids = import_problem(p, "Проверка")
    item = ids.items["x"]
    catalog = f"{API}/semesters/{sem.pk}/room-rules"
    path = f"{catalog}/{item}"
    _, token = ApiToken.issue(dispatcher, "проверка")
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    cli = ["--server", local_transport, "--json"]
    rule = dict(required_room_id=ids.rooms["r1"], pc_policy="forbid", department="Кино")
    assert json.loads(tools["set_room_rule"](sem.pk, item, **rule, pavilion=True))["pavilion"]
    saved = json.loads(tools["set_room_rule"](sem.pk, item, **rule))
    assert saved["pavilion"] and jpatch(api, path, rule).json()["pavilion"]
    assert jpatch(api, path, {**rule, "pavilion": "false"}).status_code == 422
    saved = jpatch(api, path, {**rule, "pavilion": False}).json()
    assert not saved["pavilion"]
    data = api.get(catalog).json()
    assert data["items"] == [saved]
    assert saved["department"] == "Кино" and saved["inherited_department"] == "ПиУП"
    assert [r["has_pc"] for r in data["rooms"]] == [False, True]
    assert json.loads(tools["room_rules"](sem.pk)) == data
    capsys.readouterr()
    assert main([*cli, "room-rules", str(sem.pk)]) == 0
    assert json.loads(capsys.readouterr().out) == data
    change = [*cli, "set-room-rule", str(sem.pk), str(item)]
    bad = {**rule, "required_room_id": ids.rooms["r2"]}
    assert jpatch(api, path, bad).status_code == 400
    assert main([*change, json.dumps(bad)]) == 1
    with pytest.raises(ApiError):
        tools["set_room_rule"](sem.pk, item, **bad)
    assert api.get(catalog).json() == data
    assert jpatch(api, path, {**rule, "pc_policy": "other"}).status_code == 422
    assert jpatch(api, path, {**rule, "required_room_id": 999999}).status_code == 400
    problem = build_problem(sem)
    assert problem.item_department(problem.items[0]) == "Кино"
    sched = Schedule([Assignment(str(item), Week.BOTH, "1-1", str(ids.rooms["r1"]))])
    variant = save_variant(sem, problem, sched, "Кабинет")
    moves = {"moves": [dict(item_id=item, day=1, pair=1, to_day=1, to_pair=2, to_room_id=ids.rooms["r2"])]}
    base = f"{API}/variants/{variant.pk}"
    report = jpost(api, base + "/check", moves).json()
    assert {"required_room", "pc_forbidden"} <= {v["code"] for v in report["hard"]}
    assert jpost(api, base + "/rebuild", moves).status_code == 400
    assert not sem.runs.exists() and not m.Pin.objects.filter(item_id=item).exists()
    reset = dict(required_room_id=None, pc_policy="any", department="")
    capsys.readouterr()
    assert main([*change, json.dumps(reset)]) == 0
    assert json.loads(capsys.readouterr().out) == api.get(catalog).json()["items"][0]
    assert not jpost(api, base + "/check", moves).json()["ok"]
    sem.status = m.Semester.Status.ARCHIVED
    sem.save()
    assert jpatch(api, path, rule).status_code == 400


@pytest.mark.django_db(transaction=True)
def test_pavilion_moves_and_rebuild(api):
    from scheduler.domain import Assignment, Schedule, Week
    from tests.helpers import add_item, tiny
    from timetable.services.problem import build_problem, import_problem
    from timetable.services.variants import load_variant

    p = tiny(days=[1, 3])
    add_item(p, "film", pavilion=True)
    add_item(p, "other")
    sem, ids = import_problem(p, "Съёмка")
    film, other = ids.items["film"], ids.items["other"]
    room = str(ids.rooms["r1"])
    schedule = Schedule(
        [
            Assignment(str(film), Week.BOTH, "3-3", room),
            Assignment(str(other), Week.BOTH, "1-1", room),
        ]
    )
    variant = save_variant(sem, build_problem(sem), schedule, "Исходный")
    base = f"{API}/variants/{variant.pk}"
    pin = m.Pin.objects.create(item_id=film, week=Week.BOTH.value, day=3, pair=3)
    for move, code in [
        (dict(item_id=film, day=3, pair=3, to_day=1, to_pair=2), "pavilion_weekday"),
        (dict(item_id=other, day=1, pair=1, to_day=3, to_pair=1), "pavilion_day"),
    ]:
        body = {"moves": [move]}
        assert code in {v["code"] for v in jpost(api, base + "/check", body).json()["hard"]}
        assert jpost(api, base + "/rebuild", body).status_code == 400
        assert not sem.runs.exists() and m.Pin.objects.get() == pin

    move = dict(item_id=film, day=3, pair=3, to_day=3, to_pair=2)
    assert jpost(api, base + "/rebuild", {"moves": [move], "time_limit_s": 10}).status_code == 201
    call_command("solve_worker", "--once")
    rebuilt = sem.runs.get().variants.get()
    assert rebuilt.assignments.get(item_id=film).pair == 2
    assert rebuilt.assignments.get(item_id=other).day == 1
    assert variant.assignments.get(item_id=film).pair == 3
    sem.items.update(pavilion=False)
    for saved in (variant, rebuilt):
        saved.refresh_from_db()
        assert load_variant(saved)[0].item_by_id[str(film)].pavilion


def test_pavilion_permissions_and_online_fallback(api):
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny(days=[3])
    add_item(p, "x", allow_online=True)
    sem, ids = import_problem(p, "Проверка формата")
    path = f"{API}/semesters/{sem.pk}/room-rules/{ids.items['x']}"
    rule = dict(required_room_id=None, pc_policy="any", department="", pavilion=True)
    user = User.objects.create_user("no-edit@college.example", is_staff=True)
    _, token = ApiToken.issue(user, "Без прав")
    assert jpatch(Client(HTTP_AUTHORIZATION=f"Bearer {token}"), path, rule).status_code == 403
    assert jpatch(api, path, rule).status_code == 400
    assert not sem.items.get().pavilion


@pytest.mark.django_db(transaction=True)
def test_diagnosis_proposal_copy(api, dispatcher, local_transport, monkeypatch, capsys):
    import json

    from mcp_server.client import ApiClient
    from mcp_server.service_cli import main
    from mcp_server.tools import make_tools
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny()
    p.policy.teacher_min_per_day_hard = True
    add_item(p, "short", teaching_weeks=8)
    add_item(p, "long")
    sem, ids = import_problem(p, "Диагностика")
    path = f"{API}/semesters/{sem.pk}/scenarios"
    original = jpost(api, path, {"name": "Строгий", "options": {"variants": 1, "time_limit_s": 10}}).json()
    url = f"{API}/scenarios/{original['id']}"
    run = jpost(api, url + "/runs").json()
    call_command("solve_worker", "--once")
    result = api.get(f"{API}/runs/{run['id']}").json()
    report = result["diagnosis"]
    assert report["kind"] == "infeasible"
    (proposal,) = report["proposals"]
    assert proposal["verification"] == "local" and proposal["minimum"] == 1
    assert proposal["from_week"] == 9 and proposal["allowance"]["teacher_id"] == str(ids.teachers["t1"])
    _, token = ApiToken.issue(dispatcher, "проверка")
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    text = tools["run_status"](run["id"])
    assert report["label"] in text and proposal["text"] in text
    assert sem.scenarios.count() == sem.runs.count() == 1
    ref = {"run_id": run["id"], "index": 0}
    assert jpost(api, path, {"name": "Нет", "proposal": {**ref, "index": 1}}).status_code == 400
    assert jpost(api, path, {"name": "Нет", "proposal": ref, "options": {"seed": 9}}).status_code == 400
    assert jpatch(api, url, {"options": {"seed": 13}}).status_code == 200
    tools["create_scenario"](sem.pk, "Проверка", proposal_run_id=run["id"], proposal_index=0)
    copy = sem.scenarios.get(parent_id=original["id"])
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    cli = ["--server", local_transport, "--json"]
    capsys.readouterr()
    assert main([*cli, "status", str(run["id"])]) == 3
    assert json.loads(capsys.readouterr().out)["diagnosis"] == report
    assert main([*cli, "scenario-create", str(sem.pk), "--name", "CLI", "--proposal", str(run["id"]), "0"]) == 0
    assert json.loads(capsys.readouterr().out)["options"] == copy.options
    assert copy.options["teacher_allowances"][0]["deviation"] == 1
    assert copy.options["seed"] == original["options"]["seed"]
    assert not sem.scenarios.get(pk=original["id"]).options["teacher_allowances"]
    assert sem.runs.count() == 1
    assert jpost(api, f"{API}/scenarios/{copy.pk}/runs").status_code == 201
    call_command("solve_worker", "--once")
    assert copy.runs.get().status == "done"
    sem.teacher_min_per_day_hard = False
    sem.save()
    assert jpost(api, path, {"name": "Устаревший", "proposal": ref}).status_code == 409
    assert sem.scenarios.count() == 3


@pytest.mark.django_db(transaction=True)
def test_timeout_copy_and_read_only_status(api, dispatcher, local_transport, monkeypatch):
    from ortools.sat.python import cp_model

    from mcp_server.client import ApiClient
    from mcp_server.tools import make_tools
    from scheduler.solver.cpsat import _Builder
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny()
    add_item(p, "x")
    sem, _ = import_problem(p, "Тайм-аут")
    path = f"{API}/semesters/{sem.pk}"
    run = jpost(api, path + "/runs", {"time_limit_s": 30, "variants": 1, "seed": 11}).json()
    monkeypatch.setattr(_Builder, "run", lambda *args: (cp_model.UNKNOWN, None))
    call_command("solve_worker", "--once")
    result = api.get(f"{API}/runs/{run['id']}").json()
    assert result["diagnosis"]["kind"] == "timeout"
    _, token = ApiToken.issue(dispatcher, "проверка")
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    text = tools["run_status"](run["id"])
    assert "Время поиска истекло" in text and "Гипотеза" in text and "доказана" not in text
    assert not sem.scenarios.exists()
    body = {"name": "Больше времени", "proposal": {"run_id": run["id"], "index": 0}}
    user = User.objects.create_user("read-only@college.example", is_staff=True)
    _, token = ApiToken.issue(user, "Без прав")
    assert jpost(Client(HTTP_AUTHORIZATION=f"Bearer {token}"), path + "/scenarios", body).status_code == 403
    assert not sem.scenarios.exists()
    copy = jpost(api, path + "/scenarios", body).json()
    assert copy["options"]["time_limit_s"] == 60 and copy["options"]["seed"] == 11
    assert copy["parent_id"] is None and sem.runs.count() == 1
    assert sem.runs.get().time_limit_s == 30
    queued = jpost(api, path + "/runs", {"time_limit_s": 10}).json()
    stopped = jpost(api, f"{API}/runs/{queued['id']}/cancel").json()
    assert stopped["diagnosis"]["kind"] == "cancelled"
    assert stopped["diagnosis"]["label"] in tools["run_status"](queued["id"])
