import json
from unittest.mock import patch

from mcp_server.service_cli import ApiClient, main


def test_scenario_edit_replaces_allowance_in_one_patch(monkeypatch):
    monkeypatch.setenv("RASPISANIE_TOKEN", "test")
    edit = ["--server", "http://localhost", "--json", "scenario-edit", "7"]
    visit = ["--teacher", "5", "--from-week", "9"]
    rules = [{"teacher_id": "5", "rule": "teacher_min_day", "from_week": 9}]
    scoped = ["--teacher-allowances", json.dumps(rules)]
    for flags, expected in (
        (scoped, {"visit_allowance": None, "teacher_allowances": rules}),
        (visit, {"visit_allowance": {"teacher_id": "5", "from_week": 9}, "teacher_allowances": []}),
        (["--strict"], {"visit_allowance": None, "teacher_allowances": []}),
        (["--seed", "17"], {"seed": 17}),
    ):
        with patch.object(ApiClient, "patch", return_value={}) as request:
            assert main([*edit, *flags]) == 0
            request.assert_called_once_with("/scenarios/7", {"name": None, "options": expected})
    with patch.object(ApiClient, "patch") as request:
        assert main([*edit, *visit, *scoped]) == 1
        request.assert_not_called()
