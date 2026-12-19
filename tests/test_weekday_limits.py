from scheduler.criteria import Crit
from scheduler.domain import Assignment, DayLimit, Schedule, Week
from scheduler.precheck import precheck
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.validator import validate

from .helpers import add_item, tiny
from .test_solver import solve


def test_wednesday_limit_counts_lessons_and_thursday_inherits():
    p = tiny(days=[3, 4])
    t = p.teachers[0]
    t.max_per_day, t.max_per_day_hard = 5, True
    t.weekday_limits = {3: DayLimit(4, True)}
    t.prefs = {"3-1": -2, "3-6": -2, "3-7": -2}
    for i in range(9):
        add_item(p, str(i))
    result = solve(p)
    slots = [a.slot_id for a in result.variants[0].schedule.assignments]
    assert sorted(s for s in slots if s.startswith("3-")) == ["3-2", "3-3", "3-4", "3-5"]
    assert sum(s.startswith("4-") for s in slots) == 5
    t.prefs.clear()
    add_item(p, "extra")
    assert any(f.code == "teacher_capacity" for f in precheck(p))
    t.weekday_limits[3] = DayLimit()
    assert solve(p).variants


def test_mixed_formats_count_together_and_soft_limit_penalizes_both_weeks():
    p = tiny(days=[3])
    p.policy.format_gap_min = 0
    add_item(p, "a")
    add_item(p, "b", online=True)
    t = p.teachers[0]
    t.weekday_limits = {3: DayLimit(1, True)}
    schedule = Schedule([Assignment("a", Week.BOTH, "3-1", "r1"), Assignment("b", Week.BOTH, "3-2", None)])
    assert any(v.code == "teacher_max_day" for v in validate(p, schedule).hard)
    assert not solve(p).variants
    t.weekday_limits[3] = DayLimit(1)
    result = solve(p)
    assert validate(p, result.variants[0].schedule).breakdown[Crit.TEACHER_MAX_DAY] == 2


def test_weekday_limits_snapshot_and_old_defaults():
    p = tiny()
    p.teachers[0].weekday_limits = {1: DayLimit(0, True), 2: DayLimit(), 3: DayLimit(4)}
    data = problem_to_dict(p)
    restored = problem_from_dict(data)
    assert restored.teacher_limit("t1", 1) == (0, True)
    assert restored.teacher_limit("t1", 2) == (None, False)
    assert restored.teacher_limit("t1", 3) == (4, False)
    del data["problem"]["teachers"][0]["weekday_limits"]
    assert problem_from_dict(data).teacher_limit("t1", 1) == (5, False)
