from dataclasses import replace

import pytest

from scheduler import teacher_limits as tl
from scheduler.domain import Pin, Week
from scheduler.precheck import precheck
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.validator import validate

from .helpers import add_item, tiny
from .test_solver import solve


def test_personal_minimum_periods_booking_and_ban():
    p = tiny(days=[1, 2], n_teachers=2)
    for t in p.teachers:
        t.minimum_mode = "hard"
        t.onsite_minimum = 2
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "booking", online=True, teacher_in_room=True)
    add_item(p, "colleague", teacher="t2", n=4)
    p.pins = [Pin("short", Week.BOTH, "1-1"), Pin("booking", Week.BOTH, "1-2")]
    rule = tl.TeacherAllowance(tl.MIN_DAY, "t1", from_week=13, day=1)
    p.teacher_allowances = [rule]
    p = problem_from_dict(problem_to_dict(p))
    result = solve(p)
    assert result.variants, result.diagnostics
    schedule = result.variants[0].schedule
    departures = validate(p, schedule).departures
    assert {d["week"] for d in departures} == {13, 14}
    assert all(d["teacher_id"] == "t1" and d["slots"] == ["1-2"] for d in departures)
    for change in (
        dict(from_week=14),
        dict(to_week=14),
        dict(day=2),
        dict(parity="odd"),
        dict(parity="even"),
        dict(teacher_id="t2"),
    ):
        p.teacher_allowances = [replace(rule, **change)]
        assert not validate(p, schedule).ok and not solve(p).variants
    p.teacher_allowances = [rule]
    p.teachers[0].forbid_allowances = True
    assert p.allowance_error() and not solve(p).variants
    p.teacher_allowances = []
    assert not validate(p, schedule).ok and not solve(p).variants


@pytest.mark.parametrize("rule", [tl.MAX_DAY, tl.CONSEC, tl.MIN_DAYS, tl.MAX_DAYS])
def test_other_bounds(rule):
    p = tiny(days=[1, 2])
    t = p.teachers[0]
    add_item(p, "a")
    add_item(p, "b")
    p.pins = [Pin("a", Week.BOTH, "1-1"), Pin("b", Week.BOTH, "2-1" if rule == tl.MAX_DAYS else "1-2")]
    if rule == tl.MAX_DAY:
        t.max_per_day, t.max_per_day_hard = 1, True
    elif rule == tl.CONSEC:
        t.consecutive_mode, t.max_consecutive = "hard", 1
    elif rule == tl.MIN_DAYS:
        t.min_visit_days, t.min_visit_days_hard = 2, True
    else:
        t.max_visit_days, t.max_visit_days_hard = 1, True
    assert not solve(p).variants
    a = tl.TeacherAllowance(rule, "t1")
    p.teacher_allowances = [a]
    res = solve(p)
    assert res.variants, res.diagnostics
    schedule = res.variants[0].schedule
    assert [d["week"] for d in validate(p, schedule).departures] == [1, 2]
    p.teacher_allowances = [replace(a, to_week=2)]
    assert not validate(p, schedule).ok and not solve(p).variants


@pytest.mark.parametrize("end", [1, 2, 3])
@pytest.mark.parametrize("rule", [tl.MAX_DAY, tl.CONSEC, tl.MAX_DAYS])
def test_pinned_limit_after_allowance_expires(end, rule):
    p = tiny(days=[1, 2])
    t = p.teachers[0]
    if rule == tl.MAX_DAY:
        t.max_per_day, t.max_per_day_hard = 1, True
    elif rule == tl.CONSEC:
        t.consecutive_mode, t.max_consecutive = "hard", 1
    else:
        t.max_visit_days, t.max_visit_days_hard = 1, True
    add_item(p, "a")
    add_item(p, "b", teaching_weeks=3)
    p.pins = [Pin("a", Week.BOTH, "1-1"), Pin("b", Week.BOTH, "2-1" if rule == tl.MAX_DAYS else "1-2")]
    p.teacher_allowances = [tl.TeacherAllowance(rule, "t1", to_week=end)]
    errors = [f for f in precheck(p) if f.level == "error"]
    if end == 3:
        assert not errors
    else:
        assert any(f.code == rule and f"неделя {end + 1}" in f.message for f in errors)


@pytest.mark.parametrize(
    "options, conflict",
    [({"online": True}, False), ({"allow_online": True}, False), ({"online": True, "teacher_in_room": True}, True)],
)
def test_pinned_visit_counts_only_required_presence(options, conflict):
    p = tiny(days=[1, 2])
    p.teachers[0].max_visit_days, p.teachers[0].max_visit_days_hard = 1, True
    add_item(p, "a")
    add_item(p, "b", **options)
    p.pins = [Pin("a", Week.BOTH, "1-1"), Pin("b", Week.BOTH, "2-1")]
    assert any(f.code == tl.MAX_DAYS for f in precheck(p)) == conflict


def test_pinned_streak_respects_break_and_semester_parity():
    p = tiny(days=[1, 2])
    p.semester.first_week = Week.EVEN
    p.teachers[0].consecutive_mode, p.teachers[0].max_consecutive = "hard", 1
    add_item(p, "a")
    add_item(p, "b")
    p.teacher_allowances = [tl.TeacherAllowance(tl.CONSEC, "t1", parity="even")]
    p.pins = [Pin("a", Week.BOTH, "1-1"), Pin("b", Week.BOTH, "1-3")]
    assert not [f for f in precheck(p) if f.level == "error"]
    p.pins[1] = Pin("b", Week.BOTH, "1-2")
    errors = [f for f in precheck(p) if f.code == tl.CONSEC]
    assert len(errors) == 1 and "неделя 2" in errors[0].message


def test_department_strictest_and_personal_prohibition():
    p = tiny()
    p.disciplines[0].department = "Кино"
    add_item(p, "a", n=6)
    t = p.teachers[0]
    t.max_per_day, t.max_per_day_hard = 1, True
    general = tl.TeacherAllowance(tl.MAX_DAY, department="Кино", deviation=2)
    personal = tl.TeacherAllowance(tl.MAX_DAY, "t1")
    p.teacher_allowances = [general]
    assert solve(p).variants
    for rules in ([personal, general], [general, personal]):
        p.teacher_allowances = rules
        assert not solve(p).variants
    t.forbid_allowances = True
    assert any(f.code == "visit_allowance" for f in precheck(p))


def test_week_twelve_stays_strict_and_parity_uses_semester_start():
    p = tiny()
    p.semester.first_week = Week.EVEN
    p.policy.teacher_min_per_day_hard = True
    short = add_item(p, "short", teaching_weeks=11)
    add_item(p, "long")
    a = tl.TeacherAllowance(tl.MIN_DAY, "t1", from_week=13)
    p.teacher_allowances = [a]
    assert any("неделя 12" in f.message for f in precheck(p))
    assert not solve(p).variants
    short.teaching_weeks = 12
    p.teacher_allowances = [replace(a, parity="even", to_week=13), replace(a, from_week=14)]
    assert solve(p).variants
    p.teacher_allowances = [replace(a, parity="odd", to_week=13)]
    assert p.allowance_error()


def test_department_excludes_opt_out_and_soft_minimum():
    p = tiny(n_teachers=3)
    p.disciplines[0].department = "Кино"
    for t in p.teachers:
        add_item(p, t.id, teacher=t.id)
        t.minimum_mode = "hard"
        t.onsite_minimum = 2
    p.teachers[1].forbid_allowances = True
    p.teachers[2].minimum_mode = "soft"
    p.teacher_allowances = [tl.TeacherAllowance(tl.MIN_DAY, department="Кино")]
    assert not p.allowance_error()
    assert not solve(p).variants
    p.teachers[1].forbid_allowances = False
    report = validate(p, solve(p).variants[0].schedule)
    assert {d["teacher_id"] for d in report.departures} == {"t1", "t2"}
    p.teacher_allowances = [tl.TeacherAllowance(tl.MIN_DAY, "t3")]
    assert p.allowance_error()


def test_scope_uses_same_lesson_subgroups_and_exclusions():
    from scheduler.domain import Course

    from .helpers import add_subgroups

    p = tiny(n_groups=2, n_teachers=3)
    p.courses.append(Course(2))
    p.groups[1].course = 2
    p.disciplines[0].department = "Кино"
    add_subgroups(p, "g2")
    add_item(p, "a", subgroups=["g2laba"])
    add_item(p, "b", teacher="t2", groups=["g2"], disc="d2")
    add_item(p, "c", teacher="t2", groups=["g1"])
    add_item(p, "d", teacher="t3", groups=["g2"])
    for teacher in p.teachers:
        teacher.minimum_mode = "hard"
        teacher.onsite_minimum = 2
    p.teachers[2].forbid_allowances = True
    for rule in (
        tl.TeacherAllowance(tl.MIN_DAY, group_id="g2", department="Кино"),
        tl.TeacherAllowance(tl.MIN_DAY, course=2, exclude_teacher_ids=["t2"]),
        tl.TeacherAllowance(tl.MIN_DAY, all_teachers=True, exclude_teacher_ids=["t2"]),
    ):
        p.teacher_allowances = [rule]
        assert not p.allowance_error()
        restored = problem_from_dict(problem_to_dict(p))
        assert restored.teacher_allowances == [rule]
        assert [tl.TeacherLimits(restored, t.id).bound(tl.MIN_DAY, 2, 1, 1) for t in p.teachers] == [1, 2, 2]


def test_scope_exclusions_preserve_hard_limits_and_week_boundaries():
    p = tiny(n_teachers=2, n_groups=2)
    p.policy.teacher_min_per_day_hard = True
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "long")
    add_item(p, "other", teacher="t2", groups=["g2"], n=4)
    rule = tl.TeacherAllowance(tl.MIN_DAY, all_teachers=True, exclude_teacher_ids=["t2"], from_week=13)
    p.teacher_allowances = [rule]
    schedule = solve(p).variants[0].schedule
    assert {d["teacher_id"] for d in validate(p, schedule).departures} == {"t1"}
    for change in (dict(exclude_teacher_ids=["t1"]), dict(from_week=14), dict(parity="odd")):
        p.teacher_allowances = [replace(rule, **change)]
        assert not solve(p).variants and not validate(p, schedule).ok


def test_shared_discipline_keeps_department_of_each_lesson():
    from scheduler.rule_catalog import teacher_rules

    p = tiny(n_teachers=2, n_groups=2)
    p.disciplines[0].department = "ПиУП"
    add_item(p, "kino", department="Кино")
    add_item(p, "common", teacher="t2", groups=["g2"])
    rule = tl.TeacherAllowance(tl.MAX_DAY, department="Кино")
    assert rule.targets(p, "t1") and not rule.targets(p, "t2")
    assert teacher_rules(p, "t1").departments == ["Кино"]
    assert teacher_rules(p, "t2").departments == ["ПиУП"]
