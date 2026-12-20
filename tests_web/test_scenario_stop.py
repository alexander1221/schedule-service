import json

import pytest
from django.test import Client

from accounts.models import ApiToken, User
from mcp_server.client import ApiClient, ApiError
from mcp_server.service_cli import main
from mcp_server.tools import make_tools
from tests.helpers import add_item, tiny
from timetable.services.problem import import_problem
from timetable.services.runs import claim_next

from .test_api import API, jpost


@pytest.mark.django_db(transaction=True)
def test_resume_scenario_and_stop_from_another_client(dispatcher, local_transport, monkeypatch, capsys, settings):
    settings.SOLVER_MAX_WORKERS = 2
    p = tiny()
    p.teachers[0].minimum_mode, p.teachers[0].onsite_minimum = "hard", 2
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "long")
    sem, ids = import_problem(p, "Остановка")
    tid = ids.teachers["t1"]
    _, first = ApiToken.issue(dispatcher, "MCP")
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, first))}
    assert "предел 1" in tools["teacher_rules"](sem.pk, tid)
    rule = {"teacher_id": str(tid), "rule": "teacher_min_day", "from_week": 13, "deviation": 1}
    tools["create_scenario"](sem.pk, "Строгий", options={"workers": 8, "variants": 1, "time_limit_s": 10})
    original = sem.scenarios.get()
    tools["create_scenario"](sem.pk, "Копия", parent_id=original.pk, options={"teacher_allowances": [rule]})
    scenario = sem.scenarios.get(parent=original)
    tools["run_scenario"](scenario.pk)
    queued = sem.runs.get()
    assert queued.workers == 2 and queued.teacher_allowances[0]["from_week"] == 13
    assert queued.variants_requested == 1 and queued.time_limit_s == 10
    session = Client()
    session.force_login(dispatcher)
    path = f"{API}/scenarios/{scenario.pk}"
    assert jpost(session, path + "/runs").status_code == 409
    assert sem.runs.count() == 1
    _, second = ApiToken.issue(dispatcher, "CLI")
    monkeypatch.setenv("RASPISANIE_TOKEN", second)
    flags = ["--server", local_transport, "--json"]
    capsys.readouterr()
    assert main([*flags, "scenario-show", str(scenario.pk)]) == 0
    history = json.loads(capsys.readouterr().out)
    assert history == session.get(path).json()
    assert history["options"]["workers"] == 8
    assert history["runs"][0]["id"] == queued.pk
    assert history["runs"][0]["workers"] == 2
    stop = [*flags, "stop", str(queued.pk)]
    assert main(stop) == 0
    cancelled = json.loads(capsys.readouterr().out)
    assert cancelled["status"] == "cancelled"
    assert cancelled == session.get(f"{API}/runs/{queued.pk}").json()
    assert main(stop) == 0
    assert json.loads(capsys.readouterr().out) == cancelled
    assert main([*flags, "status", str(queued.pk)]) == 3
    capsys.readouterr()
    restarted = jpost(session, path + "/runs").json()
    running = claim_next()
    assert running.pk == restarted["id"]
    assert main([*flags[:-1], "stop", str(running.pk)]) == 0
    message = capsys.readouterr().out.strip()
    assert message == tools["stop_run"](running.pk)
    assert "остановка запрошена" in message and "остановка запрошена" in tools["run_status"](running.pk)
    response = session.get(f"{API}/runs/{running.pk}").json()
    assert response["status"] == "running" and response["cancel_requested"]
    assert response["teacher_allowances"] == cancelled["teacher_allowances"]
    assert sem.runs.count() == 2 and sem.scenarios.count() == 2
    original.refresh_from_db()
    assert original.options["teacher_allowances"] == []


@pytest.mark.django_db(transaction=True)
def test_rejected_stop_does_not_change_queue(dispatcher, synthetic, local_transport, monkeypatch, capsys):
    sem = synthetic[0]
    session = Client()
    session.force_login(dispatcher)
    run = jpost(session, f"{API}/semesters/{sem.pk}/runs", {}).json()
    viewer = User.objects.create_user("viewer-stop@example.com", "pass", is_staff=True)
    for user, rid, code in [(viewer, run["id"], 403), (dispatcher, run["id"] + 1, 404)]:
        _, token = ApiToken.issue(user, "test")
        monkeypatch.setenv("RASPISANIE_TOKEN", token)
        session.force_login(user)
        assert jpost(session, f"{API}/runs/{rid}/cancel").status_code == code
        tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
        with pytest.raises(ApiError):
            tools["stop_run"](rid)
        capsys.readouterr()
        assert main(["--server", local_transport, "--json", "stop", str(rid)]) == 1
        result = capsys.readouterr()
        assert not result.out and token not in result.err and json.loads(result.err)["error"]
    assert sem.runs.get().status == "queued"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "options", [{"time_limit_s": 9}, {"time_limit_s": 7201}, {"workers": 0}, {"variants": 0}, {"variants": 11}]
)
def test_invalid_resource_limits_rejected_before_save(dispatcher, synthetic, options):
    client = Client()
    client.force_login(dispatcher)
    sem = synthetic[0]
    base = f"{API}/semesters/{sem.pk}"
    assert jpost(client, base + "/scenarios", {"name": "Неверный", "options": options}).status_code == 422
    assert jpost(client, base + "/runs", options).status_code == 422
    assert not sem.scenarios.exists() and not sem.runs.exists()


@pytest.mark.django_db(transaction=True)
def test_direct_priorities_match_and_require_permission(dispatcher, synthetic, local_transport, monkeypatch):
    sem = synthetic[0]
    viewer = User.objects.create_user("viewer-priorities@example.com", "pass", is_staff=True)
    levels = [["group_pref"], ["teacher_pref"]]
    optimization = {"mode": "lex", "lex_levels": levels}
    flags = [
        "--server",
        local_transport,
        "--json",
        "start",
        str(sem.pk),
        "--mode",
        "lex",
        "--levels",
        json.dumps(levels),
    ]
    session = Client()
    session.force_login(viewer)
    url = f"{API}/semesters/{sem.pk}/runs"
    assert jpost(session, url, {"optimization": optimization}).status_code == 403
    _, denied = ApiToken.issue(viewer, "Без прав")
    monkeypatch.setenv("RASPISANIE_TOKEN", denied)
    assert main(flags) == 1
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, denied))}
    with pytest.raises(ApiError):
        tools["start_calculation"](sem.pk, optimization=optimization)
    assert not sem.runs.exists()

    _, token = ApiToken.issue(dispatcher, "Диспетчер")
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    assert main(flags) == 0
    first = sem.runs.get()
    tools = {t.name: t.fn for t in make_tools(ApiClient(local_transport, token))}
    tools["stop_run"](first.pk)
    tools["start_calculation"](sem.pk, optimization=optimization)
    second = sem.runs.exclude(pk=first.pk).get()
    assert first.input_snapshot["profile"] == second.input_snapshot["profile"]
    assert second.input_snapshot["profile"]["lex_levels"] == levels
    assert second.input_snapshot["profile"]["mode"] == "lex"
