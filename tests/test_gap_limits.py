import pytest

from scheduler.domain import Assignment, GapLimits, Pin, Schedule, Week
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.solver import Status
from scheduler.validator import validate

from .helpers import add_item, tiny
from .test_solver import solve


@pytest.mark.parametrize(
    ("limits", "code"),
    [
        (None, "teacher_gap_consent"),
        (GapLimits(120, 2, 3), "teacher_gap_minutes"),
        (GapLimits(240, 1, 3), "teacher_gap_day"),
        (GapLimits(240, 2, 2), "teacher_gap_week"),
        (GapLimits(140, 2, 3), None),
    ],
)
def test_pinned_gaps_after_short_course(limits, code):
    p = tiny(days=[1, 2])
    rows = []
    for sid in ("1-2", "1-3", "1-4", "1-6", "2-2", "2-4"):
        add_item(p, sid, teaching_weeks=2 if sid == "1-3" else None)
        p.pins.append(Pin(sid, Week.BOTH, sid))
        rows.append(Assignment(sid, Week.BOTH, sid, "r1"))
    data = problem_to_dict(p)
    del data["problem"]["gap_limits"]
    assert not problem_from_dict(data).gap_limits
    if limits:
        p.gap_limits["t1"] = limits
    p = problem_from_dict(problem_to_dict(p))
    report = validate(p, Schedule(rows))
    result = solve(p)
    if code:
        assert {issue.code for issue in report.hard} == {code}
        assert result.status == Status.INFEASIBLE
    else:
        assert report.ok
        assert result.variants


@pytest.mark.parametrize("first", [Week.EVEN, Week.ODD])
def test_gap_only_after_short_course_requires_consent(first):
    p = tiny()
    p.semester.first_week = first
    rows = []
    for pair in ("2", "3", "4"):
        add_item(p, pair, teaching_weeks=2 if pair == "3" else None)
        p.pins.append(Pin(pair, Week.BOTH, f"1-{pair}"))
        rows.append(Assignment(pair, Week.BOTH, f"1-{pair}", "r1"))
    errors = validate(p, Schedule(rows)).hard
    assert len(errors) == 2
    assert {v.week for v in errors} == {"even", "odd"}
    assert all(v.code == "teacher_gap_consent" and v.slot == "1-4" and v.items == ("4",) for v in errors)
    assert solve(p).status == Status.INFEASIBLE
    p.gap_limits["t1"] = GapLimits(140, 1, 1)
    assert validate(p, Schedule(rows)).ok
    assert solve(p).variants


@pytest.mark.parametrize("dimension", ["minutes", "per_day", "per_week"])
def test_independent_soft_targets_keep_a_hard_ceiling(dimension):
    from scheduler.criteria import Crit, WeightProfile
    from scheduler.solver import SolveParams
    from scheduler.solver.cpsat import _Builder

    p = tiny(days=[1, 2])
    rows = []
    for sid in ("1-2", "1-4", "1-6", "2-2", "2-4"):
        add_item(p, sid)
        p.pins.append(Pin(sid, Week.BOTH, sid))
        rows.append(Assignment(sid, Week.BOTH, sid, "r1"))
    bounds = {"minutes": 140, "per_day": 2, "per_week": 3}
    maximum = bounds[dimension]
    bounds[dimension] -= 1
    p.gap_limits["t1"] = GapLimits(**bounds)
    assert solve(p).status == Status.INFEASIBLE
    bounds["max_" + dimension] = maximum
    p.gap_limits["t1"] = GapLimits(**bounds)
    p = problem_from_dict(problem_to_dict(p))
    report = validate(p, Schedule(rows))
    assert report.ok and not report.departures
    assert len(report.warnings) == (4 if dimension == "minutes" else 2)
    builder = _Builder(p, WeightProfile(), None)
    builder.build()
    status, solver = builder.run(SolveParams(workers=1, time_limit_s=5), 0, None)
    assert status.name == "OPTIMAL"
    score = sum(solver.value(expr) for expr in builder.crit[Crit.TEACHER_GAPS])
    assert score == report.breakdown[Crit.TEACHER_GAPS]


def test_extension_is_separate_from_consent_and_only_reports_actual_excess():
    from scheduler.teacher_limits import GAP_EXTENSION, TeacherAllowance

    p = tiny()
    for pair in ("2", "4"):
        add_item(p, pair)
        p.pins.append(Pin(pair, Week.BOTH, f"1-{pair}"))
    p.gap_limits["t1"] = GapLimits(110, 1, 1, max_minutes=120)
    assert solve(p).status == Status.INFEASIBLE
    p.teacher_allowances = [TeacherAllowance(GAP_EXTENSION, "t1", minutes=140, per_day=1, per_week=1)]
    schedule = solve(p).variants[0].schedule
    report = validate(p, schedule)
    assert [(d["actual"], d["baseline"]) for d in report.departures] == [(140, 120)] * 2
    p.gap_limits["t1"] = GapLimits(110, 1, 1, max_minutes=140)
    assert not validate(p, schedule).departures
    p.gap_limits.clear()
    assert p.allowance_error()


def test_extension_reports_each_daily_and_weekly_excess_once_and_respects_both_bounds():
    from dataclasses import replace

    from scheduler.teacher_limits import GAP_EXTENSION, TeacherAllowance

    p = tiny(days=[1, 2])
    for sid in ("1-2", "1-4", "1-6", "2-2", "2-4"):
        add_item(p, sid)
        p.pins.append(Pin(sid, Week.BOTH, sid))
    p.gap_limits["t1"] = GapLimits(140, 1, 2)
    rule = TeacherAllowance(GAP_EXTENSION, "t1", minutes=140, per_day=2, per_week=3)
    p.teacher_allowances = [rule]
    schedule = solve(p).variants[0].schedule
    report = validate(p, schedule)
    assert sorted((d["rule"], d["actual"], d["baseline"]) for d in report.departures) == sorted(
        [(GAP_EXTENSION + "_day", 2, 1), (GAP_EXTENSION + "_week", 3, 2)] * 2
    )
    for stricter in (replace(rule, per_day=1), replace(rule, per_week=2)):
        p.teacher_allowances = [rule, stricter]
        assert not validate(p, schedule).ok
        assert solve(p).status == Status.INFEASIBLE
