"""Проверка с реальным HTTP и React. Запускать явно из корня проекта."""

import json
import os
import subprocess

import pytest
from django.core.management import call_command

from accounts.models import ApiToken
from mcp_server.client import ApiClient
from mcp_server.service_cli import main
from mcp_server.tools import make_tools
from tests.helpers import add_item, tiny
from timetable.models import WeightPreset
from timetable.services.problem import import_problem


@pytest.mark.django_db(transaction=True)
def test_scenario_handoff(dispatcher, live_server, monkeypatch, capsys):
    problem = tiny(n_teachers=2, n_groups=2)
    problem.policy.teacher_min_per_day_hard = True
    problem.rooms[1].equipment = ["pc"]
    problem.disciplines[0].department = "ПиУП"
    add_item(problem, "short", teaching_weeks=12)
    add_item(problem, "long")
    add_item(problem, "other", teacher="t2", groups=["g2"], n=4)
    sem, ids = import_problem(problem, "Проверка")
    preset = WeightPreset.objects.create(name="База", weights={"teacher_pref": 7})
    _, token = ApiToken.issue(dispatcher, "test")
    client = ApiClient(live_server.url, token)
    tools = {t.name: t.fn for t in make_tools(client)}
    options = dict(
        time_limit_s=10,
        variants=1,
        workers=1,
        seed=17,
        min_diff=0,
        preset_id=preset.pk,
        weight_overrides={"teacher_pref": 0},
        optimization={"mode": "lex", "lex_levels": [["teacher_pref"]]},
    )
    tools["set_room_rule"](sem.pk, ids.items["long"], None, "forbid", "Кино", pavilion=True)
    tools["create_scenario"](sem.pk, "Агент", options=options)
    parent = sem.scenarios.get()
    original = parent.options
    excluded = str(ids.teachers["t2"])
    subprocess.run(
        ["npm", "test", "--", "integration/scenario.test.jsx"],
        cwd="frontend",
        env=dict(
            os.environ,
            SCENARIO_TEST_TOKEN=token,
            SCENARIO_TEST_URL=live_server.url,
            TEST_SEM=str(sem.pk),
            TEST_EXCLUDE=excluded,
            TEST_SID=str(parent.pk),
            TEST_ITEM=str(ids.items["long"]),
            TEST_PLAIN=str(ids.rooms["r1"]),
            TEST_PC=str(ids.rooms["r2"]),
        ),
        check=True,
        timeout=60,
    )
    copy = sem.scenarios.get(parent=parent)
    monkeypatch.setenv("RASPISANIE_TOKEN", token)
    capsys.readouterr()
    assert main(["--server", live_server.url, "--json", "room-rules", str(sem.pk)]) == 0
    catalog = json.loads(capsys.readouterr().out)
    assert catalog == client.get(f"/semesters/{sem.pk}/room-rules") == json.loads(tools["room_rules"](sem.pk))
    lesson = next(i for i in catalog["items"] if i["id"] == ids.items["long"])
    assert lesson["pavilion"] is False
    assert lesson["department"] == "Кино" and lesson["inherited_department"] == "ПиУП"
    assert lesson["required_room_id"] == ids.rooms["r1"] and lesson["pc_policy"] == "forbid"
    assert main(["--server", live_server.url, "--json", "scenario-show", str(copy.pk)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result == client.get(f"/scenarios/{copy.pk}")
    saved = result["options"]
    assert {k: saved[k] for k in options} == options
    (rule,) = saved["teacher_allowances"]
    assert rule["course"] == 1 and rule["exclude_teacher_ids"] == [excluded]
    assert rule["from_week"] == 13
    preview = client.post(f"/semesters/{sem.pk}/runs/preview", saved)
    assert json.loads(tools["preview_calculation"](sem.pk, saved)) == preview
    run = sem.runs.get()
    assert run.scenario_id == copy.pk
    call_command("solve_worker", "--once")
    variant = run.variants.get()
    assert variant.assignments.get(item_id=ids.items["long"]).room_id == ids.rooms["r1"]
    params = variant.params
    assert params["scoring_profile"] == preview["profile"]
    departures = params["departures"]
    assert {x["teacher_id"] for x in departures} == {str(ids.teachers["t1"])}
    assert {x["week"] for x in departures} == {13, 14}
    parent.refresh_from_db()
    preset.refresh_from_db()
    assert parent.options == original
    assert preset.weights == {"teacher_pref": 7} and preset.mode == "weighted"
