from scheduler.criteria import Crit
from scheduler.domain import Assignment, Pin, Schedule, Week
from scheduler.precheck import precheck
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.validator import validate

from .helpers import add_item, tiny
from .test_solver import solve


def test_min_and_max_count_distinct_days_and_ignore_remote_teaching():
    p = tiny(days=[1, 2, 3])
    t = p.teachers[0]
    t.min_visit_days = t.max_visit_days = 2
    t.min_visit_days_hard = t.max_visit_days_hard = True
    for i in range(3):
        add_item(p, str(i))
    add_item(p, "home", online=True)
    p.pins.append(Pin("home", Week.BOTH, "3-1"))
    t.prefs = {slot.id: -3 for slot in p.grid.day_slots(3)}
    result = solve(p)
    visits = {a.slot_id[0] for a in result.variants[0].schedule.assignments if a.item_id != "home"}
    assert visits == {"1", "2"}
    t.max_visit_days = t.min_visit_days = 1
    assert solve(p).variants
    t.prefs.clear()
    p.pins.extend(Pin(str(i), Week.BOTH, f"{i + 1}-2") for i in range(2))
    assert not solve(p).variants


def test_minimum_after_short_course_and_weeks_without_visits():
    p = tiny(days=[1, 2])
    t = p.teachers[0]
    t.min_visit_days = 2
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "long")
    p.pins.extend([Pin("short", Week.BOTH, "1-1"), Pin("long", Week.BOTH, "2-1")])
    schedule = solve(p).variants[0].schedule
    assert validate(p, schedule).breakdown[Crit.TEACHER_MIN_VISITS] == 2
    t.min_visit_days_hard = True
    assert any("неделе 13" in f.message for f in precheck(p))
    assert not solve(p).variants
    p.items[1].teaching_weeks = 12
    assert solve(p).variants


def test_alternating_visit_days_and_booking_are_counted_per_week():
    p = tiny(days=[1, 2])
    t = p.teachers[0]
    t.max_visit_days = 1
    add_item(p, "a")
    add_item(p, "b", n=1, online=True, teacher_in_room=True)
    schedule = Schedule([Assignment("a", Week.BOTH, "1-1", "r1"), Assignment("b", Week.ODD, "2-1", "r1")])
    report = validate(p, schedule)
    assert report.ok and report.breakdown[Crit.TEACHER_MAX_VISITS] == 1
    t.max_visit_days_hard = True
    assert len([v for v in validate(p, schedule).hard if v.code == "teacher_max_visits"]) == 1


def test_fallback_counts_as_remote_but_cannot_bypass_hard_minimum():
    p = tiny()
    t = p.teachers[0]
    t.max_visit_days = 0
    t.max_visit_days_hard = True
    add_item(p, "flex", allow_online=True)
    assert solve(p).variants[0].schedule.assignments[0].online_fallback
    t.max_visit_days = None
    t.min_visit_days = 1
    t.min_visit_days_hard = True
    t.prefs = {slot.id: -3 for slot in p.slots}
    assert not solve(p).variants


def test_visit_capacity_and_old_snapshot():
    p = tiny(days=[1, 2])
    t = p.teachers[0]
    t.max_visit_days = 1
    t.max_visit_days_hard = True
    t.max_per_day, t.max_per_day_hard = 2, True
    add_item(p, "a", n=6)
    assert any(f.code == "teacher_max_visits" for f in precheck(p))
    data = problem_to_dict(p)
    assert problem_from_dict(data).teachers[0].max_visit_days == 1
    row = data["problem"]["teachers"][0]
    for key in list(row):
        if "visit_days" in key:
            del row[key]
    old = problem_from_dict(data)
    assert old.visit_periods(old.teachers[0]) == []


def test_minimum_alone_requires_two_days_but_not_for_home_only_week():
    p = tiny(days=[1, 2, 3])
    t = p.teachers[0]
    t.min_visit_days, t.min_visit_days_hard = 2, True
    add_item(p, "home", online=True)
    assert solve(p).variants
    for name in ("a", "b"):
        add_item(p, name, n=1)
    result = solve(p)
    visits = [a for a in result.variants[0].schedule.assignments if a.item_id != "home"]
    assert visits[0].week == visits[1].week
    assert visits[0].slot_id[0] != visits[1].slot_id[0]
