import json

import pytest

from scheduler import benchmark, cli

from .helpers import add_item, tiny
from .test_solver import solve


def test_benchmark_repeats_same_input_and_uses_independent_seed(monkeypatch, tmp_path):
    from scheduler.generator import Generated

    p = tiny()
    add_item(p, "item")
    sched = solve(p).variants[0].schedule
    monkeypatch.setattr(benchmark, "generate", lambda _: Generated(p, sched))
    output = tmp_path / "bench.json"
    assert (
        cli.main(
            ["bench", "--case", "3:1.0", "--solver-seed", "0", "--workers", "1", "--repeat", "2", "-o", str(output)]
        )
        == 0
    )
    a, b = json.loads(output.read_text(encoding="utf-8"))
    assert [a["repeat"], b["repeat"]] == [1, 2]
    assert a["input_sha256"] == b["input_sha256"]
    assert a["solver_seed"] == 0 and a["seed"] == 3 and a["tightness"] == 1.0
    assert a["hard_violations"] == 0 and a["room_cuts"] == 0 and a["room_s"] >= 0
    assert a["progress"] and a["total_s"] >= a["first_s"]
    assert a["waiting"] == a["planted_waiting"]
    assert a["waiting"]["teacher"]["minutes"] == 0
    assert a["environment"]["ortools"]


def test_invalid_benchmark_budget():
    with pytest.raises(SystemExit):
        cli.main(["bench", "--time", "0"])
