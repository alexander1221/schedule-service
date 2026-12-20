from dataclasses import replace

import pytest

from scheduler.domain import Assignment, GapLimits, Pin, Schedule, Week
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.solver import Status
from scheduler.teacher_limits import GAP_DRAFT, TeacherAllowance
from scheduler.validator import validate

from .helpers import add_item, tiny
from .test_solver import solve


def draft():
    p = tiny()
    rows = []
    for pair in ("2", "3", "4"):
        add_item(p, pair, teaching_weeks=2 if pair == "3" else None)
        p.pins.append(Pin(pair, Week.BOTH, f"1-{pair}"))
        rows.append(Assignment(pair, Week.BOTH, f"1-{pair}", "r1"))
    p.teacher_allowances = [TeacherAllowance(GAP_DRAFT, "t1", from_week=3, minutes=140, per_day=1, per_week=1)]
    return problem_from_dict(problem_to_dict(p)), Schedule(rows)


def test_draft_reports_gaps_without_altering_consent():
    p, schedule = draft()
    assert solve(p).variants
    report = validate(p, schedule)
    assert report.ok and not p.gap_limits
    assert [(d["week"], d["actual"], d["slots"]) for d in report.departures] == [
        (week, 140, ["1-2", "1-4"]) for week in (3, 4)
    ]
    p.teacher_allowances.clear()
    assert not validate(p, schedule).ok
    assert solve(p).status == Status.INFEASIBLE


@pytest.mark.parametrize("change", [{"to_week": 5}, {"parity": "odd"}, {"minutes": 139}, {"from_week": 4}])
def test_draft_respects_period_and_limits(change):
    p, schedule = draft()
    p.teacher_allowances = [replace(p.teacher_allowances[0], **change)]
    assert not validate(p, schedule).ok
    assert solve(p).status == Status.INFEASIBLE


def test_strictest_overlap_and_personal_prohibition():
    p, schedule = draft()
    rule = p.teacher_allowances[0]
    p.teacher_allowances.append(replace(rule, from_week=7, to_week=7, minutes=120))
    assert solve(p).status == Status.INFEASIBLE
    assert [v.code for v in validate(p, schedule).hard] == ["teacher_gap_minutes"]
    p.teachers[0].forbid_allowances = True
    assert p.allowance_error()
    p.teachers[0].forbid_allowances = False
    p.gap_limits["t1"] = GapLimits(120, 1, 1)
    assert p.allowance_error()


@pytest.mark.parametrize("change", [{"per_day": None}, {"minutes": 0}, {"per_week": 73}, {"teacher_id": None}])
def test_incomplete_or_unbounded_permission_rejected(change):
    p, _ = draft()
    p.teacher_allowances = [replace(p.teacher_allowances[0], **change)]
    assert p.allowance_error()


def test_cli_and_mcp_show_gap_minutes_and_consent_requirement():
    from mcp_server.calculations import describe

    p, schedule = draft()
    run = dict(
        id=1,
        status_label="done",
        variants_requested=1,
        time_limit_s=10,
        preset_id=None,
        workers=1,
        seed=0,
        min_diff=1,
        name_prefix="test",
        variant_ids=[2],
        teacher_allowances=[vars(p.teacher_allowances[0])],
        departures={"2": validate(p, schedule).departures},
        message="",
    )
    text = describe(run)
    assert "только черновик" in text
    assert "окно 140 мин, требуется согласие" in text


def test_solver_avoids_optional_gaps_when_adjacent_pairs_are_available():
    p = tiny()
    add_item(p, "first")
    add_item(p, "second")
    p.pins.append(Pin("first", Week.BOTH, "1-2"))
    p.teacher_allowances = [TeacherAllowance(GAP_DRAFT, "t1", minutes=140, per_day=1, per_week=1)]
    schedule = solve(p).variants[0].schedule
    assert not validate(p, schedule).departures
    p.teacher_allowances.clear()
    assert validate(p, schedule).ok
