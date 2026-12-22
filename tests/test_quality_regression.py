"""Контрольные задачи с известной ценой лучшего расписания (#49, docs/QUALITY.md)."""

from dataclasses import replace

import pytest

from scheduler.criteria import Crit
from scheduler.domain import Week
from scheduler.reports import teacher_hours
from scheduler.serialization import load_json, problem_from_dict, schedule_from_dict
from scheduler.solver import CpSatSolver, SolveParams, Status
from scheduler.validator import validate

from .quality_cases import write_cases


@pytest.fixture(scope="module")
def cases(tmp_path_factory):
    directory = tmp_path_factory.mktemp("quality")
    write_cases(directory)
    return directory


def _problem(cases, name):
    return problem_from_dict(load_json(cases / f"{name}.json"))


def _solve(problem, reference=None):
    params = SolveParams(seed=0, workers=1, time_limit_s=5, reference=reference)
    return CpSatSolver().solve(problem, params)


def _check(problem, total, breakdown, *, reference=None):
    result = _solve(problem, reference)
    assert result.status in (Status.OPTIMAL, Status.FEASIBLE), (result.status, result.diagnostics)
    (variant,) = result.variants
    report = validate(problem, variant.schedule, reference=reference)
    assert report.ok, report.summary()
    assert variant.total == report.total == total, report.summary()
    assert {c: n for c, n in report.breakdown.items() if n} == breakdown, report.summary()
    assert {c: n for c, n in variant.breakdown.items() if n} == breakdown
    return variant.schedule


@pytest.mark.parametrize(
    "name,total,breakdown",
    [
        ("regular", 0, {}),
        ("overloaded", 320, {Crit.COURSE_MAX_DAY: 8}),
    ],
    ids=["regular", "overloaded"],
)
def test_semester(cases, name, total, breakdown):
    _check(_problem(cases, name), total, breakdown)


def test_room_shortage(cases):
    # Вторую пару придётся занять. Какая из групп пойдёт второй, несущественно.
    schedule = _check(_problem(cases, "room_shortage"), 200, {Crit.TEACHER_PREF: 20})
    assert sorted((a.slot_id, a.room_id) for a in schedule.assignments) == [("1-1", "r1"), ("1-2", "r1")]


def test_infeasible(cases):
    result = _solve(_problem(cases, "infeasible"))
    assert result.status is Status.INFEASIBLE
    assert not result.variants
    assert result.diagnostics


def test_short_course(cases):
    p = _problem(cases, "short_course")
    schedule = _check(p, 40, {Crit.TEACHER_MIN_DAY: 2})
    assert {(a.item_id, a.slot_id) for a in schedule.assignments} == {("long", "1-1"), ("short", "1-2")}
    assert [teacher_hours(p, schedule, week)[0].hours_actual for week in (8, 9)] == [4, 2]


def test_rebuild(cases):
    p = _problem(cases, "rebuild")
    reference = schedule_from_dict(load_json(cases / "reference.json"))
    before = validate(replace(p, pins=[]), reference)
    assert before.ok and before.total == 0, before.summary()
    schedule = _check(p, 50, {Crit.CHANGES: 1}, reference=reference)
    rows = schedule.by_item()
    (moved,) = rows["i1"]
    assert (moved.week, moved.slot_id) == (Week.BOTH, "1-4")
    for unchanged in reference.assignments[1:]:
        assert rows[unchanged.item_id] == [unchanged]
