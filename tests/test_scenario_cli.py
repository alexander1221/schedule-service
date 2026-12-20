import json
from unittest.mock import patch

import pytest

from mcp_server.service_cli import ApiClient, main


@pytest.mark.parametrize(
    ("status", "label", "pending"),
    [
        ("queued", "в очереди", False),
        ("running", "в работе", True),
        ("cancelled", "остановлено", False),
        ("done", "готово", False),
        ("failed", "ошибка", False),
    ],
)
def test_stop_posts_once_and_reports_actual_state(monkeypatch, capsys, status, label, pending):
    monkeypatch.setenv("RASPISANIE_TOKEN", "test")
    response = dict(id=17, status=status, status_label=label, cancel_requested=pending)
    for flags in ([], ["--json"]):
        with patch.object(ApiClient, "post", return_value=response) as post, patch.object(ApiClient, "get") as get:
            assert main(["--server", "http://localhost", *flags, "stop", "17"]) == 0
            post.assert_called_once_with("/runs/17/cancel")
            get.assert_not_called()
        captured = capsys.readouterr()
        assert not captured.err
        if flags:
            assert json.loads(captured.out) == response
        else:
            assert "17" in captured.out and label in captured.out
            assert ("остановка запрошена" in captured.out) == pending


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


def test_weights_reset_and_invalid_json(monkeypatch):
    monkeypatch.setenv("RASPISANIE_TOKEN", "test")
    args = ["--server", "http://localhost", "--json", "scenario-edit", "7", "--weights"]
    with patch.object(ApiClient, "patch", return_value={}) as request:
        for value in ("null", "[]", "{"):
            assert main([*args, value]) == 1
        request.assert_not_called()
        assert main([*args, "{}"]) == 0
        request.assert_called_once_with("/scenarios/7", {"name": None, "options": {"weight_overrides": {}}})


def test_levels_require_lex(monkeypatch):
    monkeypatch.setenv("RASPISANIE_TOKEN", "test")
    args = ["--server", "http://localhost", "--json", "scenario-edit", "7"]
    with patch.object(ApiClient, "patch", return_value={}) as request:
        for flags in ([], ["--mode", "weighted"], ["--mode", "profile"]):
            assert main([*args, *flags, "--levels", '[["group_pref"]]']) == 1
        request.assert_not_called()
        assert main([*args, "--mode", "lex"]) == 0
        request.assert_called_once_with("/scenarios/7", {"name": None, "options": {"optimization": {"mode": "lex"}}})
