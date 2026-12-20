from scheduler.criteria import Crit
from scheduler.domain import Assignment, DayLimit, GapLimits, Pin, Schedule, Week
from scheduler.precheck import precheck
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.validator import validate

from .helpers import add_item, tiny
from .test_solver import solve


def test_hard_run_limit_allows_four_lessons_with_a_free_pair():
    p = tiny(days=[3])
    t = p.teachers[0]
    t.consecutive_mode = "hard"
    t.max_consecutive = 2
    p.gap_limits[t.id] = GapLimits(140, 1, 1)
    t.weekday_limits[3] = DayLimit(4, True)
    t.prefs = {"3-6": -2, "3-7": -2}
    for i in range(4):
        add_item(p, str(i))
    result = solve(p)
    assert sorted(a.slot_id for a in result.variants[0].schedule.assignments) == ["3-1", "3-2", "3-4", "3-5"]
    p.pins.extend(Pin(str(i), Week.BOTH, f"3-{i + 1}") for i in range(3))
    assert not solve(p).variants
    p.pins.clear()
    t.prefs["3-5"] = -2
    assert any(f.code == "teacher_capacity" and "подряд" in f.message for f in precheck(p))
    assert not solve(p).variants


def test_soft_run_penalty_includes_online_and_lunch_and_counts_each_excess_pair():
    p = tiny()
    p.policy.format_gap_min = 0
    t = p.teachers[0]
    t.consecutive_mode = "soft"
    t.max_consecutive = 2
    t.prefs = {"1-1": -2, "1-6": -2, "1-7": -2}
    for i in range(4):
        add_item(p, str(i), online=i == 3)
    schedule = solve(p).variants[0].schedule
    assert validate(p, schedule).breakdown[Crit.TEACHER_MAX_CONSEC] == 4
    t.consecutive_mode = "hard"
    assert any(v.code == "teacher_max_consec" for v in validate(p, schedule).hard)


def test_inherited_run_limit_is_per_week_and_can_be_disabled_individually():
    p = tiny(n_teachers=2)
    p.policy.teacher_max_consecutive = 1
    p.policy.teacher_max_consecutive_hard = True
    add_item(p, "a", n=1)
    add_item(p, "b", n=1)
    schedule = Schedule([Assignment("a", Week.ODD, "1-1", "r1"), Assignment("b", Week.EVEN, "1-2", "r1")])
    assert validate(p, schedule).ok
    p.teachers[0].consecutive_mode = "off"
    data = problem_to_dict(p)
    restored = problem_from_dict(data)
    assert restored.teacher_consecutive_limit("t1") == (None, False)
    assert restored.teacher_consecutive_limit("t2") == (1, True)
    for t in data["problem"]["teachers"]:
        del t["consecutive_mode"], t["max_consecutive"]
    policy = data["problem"]["policy"]
    del policy["teacher_max_consecutive"], policy["teacher_max_consecutive_hard"]
    assert problem_from_dict(data).teacher_consecutive_limit("t1") == (None, False)
