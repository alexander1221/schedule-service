from datetime import date

from scheduler.criteria import Crit
from scheduler.domain import Assignment, Pin, Schedule, SyncBlock, Week
from scheduler.precheck import precheck
from scheduler.reports import teacher_hours
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.validator import validate
from timetable.export.ics import schedule_ics
from timetable.services.views import free_rooms, grid

from .helpers import add_item, reset, tiny
from .test_solver import slots_of, solve


def test_reserve_last_pair_for_short_block_then_release_room_without_rescheduling():
    p = tiny(days=[3], rooms=1)
    add_item(p, "long")
    add_item(p, "english")
    p.blocks.append(SyncBlock("b", "Английский", ["g1"], ["english"], teaching_weeks=8))
    reset(p)
    t = p.teachers[0]
    t.prefs = {slot.id: -2 for slot in p.slots if slot.pair not in (4, 5)}
    t.free_from_week = {"3-5": 9}

    result = solve(p)
    assert slots_of(result, "long") == [("3-4", "both")]
    assert slots_of(result, "english") == [("3-5", "both")]
    schedule = result.variants[0].schedule
    for by, key in [("teacher", "t1"), ("group", "g1"), ("room", "r1")]:
        for number, expected in [(8, [4, 5]), (9, [4])]:
            rows = grid(p, schedule, by, key, Week.ODD, number)
            assert [r.pair for r in rows if any(r.cells)] == expected
    for number, free in [(8, []), (9, [5])]:
        rooms = free_rooms(p, schedule, 3, 4, 5, (Week.ODD,), week_number=number)
        assert [pair for room in rooms for pair in room.free_pairs] == free
    assert [teacher_hours(p, schedule, n)[0].hours_actual for n in (8, 9)] == [4, 2]
    cal = schedule_ics(
        p,
        schedule,
        "teacher",
        "t1",
        start=date(2027, 1, 11),
        end=date(2027, 6, 30),
        first_week=Week.ODD,
        cal_name="Проверка",
        uid_prefix="test",
    )
    assert "UNTIL=20270307T205900Z" in cal
    assert "UNTIL=20270630T205900Z" in cal


def test_soft_request_can_be_violated_and_hard_request_blocks_long_lesson():
    p = tiny()
    add_item(p, "long")
    t = p.teachers[0]
    t.prefer_free_from_week = {"1-1": 9}
    sched = Schedule([Assignment("long", Week.BOTH, "1-1", "r1")])
    report = validate(p, sched)
    assert report.ok and report.breakdown[Crit.TEACHER_PREF] > 0
    t.free_from_week = {"1-1": 9}
    assert any(v.code == "teacher_free_from_week" for v in validate(p, sched).hard)


def test_alternating_lesson_can_finish_before_free_period_on_matching_parity():
    p = tiny()
    add_item(p, "short", n=1, teaching_weeks=9)
    t = p.teachers[0]
    t.free_from_week = {s.id: 9 for s in p.slots}
    result = solve(p)
    assert slots_of(result, "short")[0][1] == "even"


def test_short_lesson_cannot_mask_hard_daily_minimum_later_in_semester():
    p = tiny()
    p.policy.teacher_min_per_day = 2
    p.policy.teacher_min_per_day_hard = True
    p.courses[0].limits.min_per_day = 2
    p.courses[0].limits.min_per_day_hard = True
    add_item(p, "short", teaching_weeks=8)
    add_item(p, "long")
    schedule = Schedule([Assignment("short", Week.BOTH, "1-1", "r1"), Assignment("long", Week.BOTH, "1-2", "r1")])
    report = validate(p, schedule)
    assert {"teacher_min_day", "course_min_day"} <= {v.code for v in report.hard if "неделя 9" in v.message}
    assert not solve(p).variants


def test_whole_days_can_be_reserved_for_lessons_finishing_early():
    p = tiny(days=[2, 3, 4])
    add_item(p, "long")
    add_item(p, "short", teaching_weeks=8)
    t = p.teachers[0]
    t.free_from_week = {s.id: 9 for s in p.slots if s.day in (2, 4)}
    p.pins = [Pin("short", Week.BOTH, "2-1")]
    result = solve(p)
    assert slots_of(result, "long")[0][0].startswith("3-")
    rows = grid(p, result.variants[0].schedule, "teacher", "t1", Week.ODD, 9)
    assert all(not row.cells[0] and not row.cells[2] for row in rows)


def test_personal_minimum_after_week_twelve_and_legacy_snapshot():
    p = tiny(n_teachers=2)
    p.policy.teacher_min_per_day_hard = True
    add_item(p, "short", teaching_weeks=12)
    add_item(p, "long")
    t = p.teachers[0]
    t.minimum_mode = "soft"
    t.onsite_minimum = 2
    assert p.teacher_minimum("t2") == (2, True)
    schedule = solve(p).variants[0].schedule
    report = validate(p, schedule)
    assert report.ok and report.breakdown[Crit.TEACHER_MIN_DAY] == 2
    assert problem_from_dict(problem_to_dict(p)).teacher_minimum("t1") == (2, False)
    data = problem_to_dict(p)
    for teacher in data["problem"]["teachers"]:
        del teacher["minimum_mode"], teacher["onsite_minimum"]
    old = problem_from_dict(data)
    assert any("неделя 13" in v.message for v in validate(old, schedule).hard)
    t.minimum_mode = "off"
    t.onsite_minimum = None
    assert validate(p, schedule).breakdown.get(Crit.TEACHER_MIN_DAY, 0) == 0
    p.policy.teacher_min_per_day_hard = False
    t.minimum_mode = "hard"
    t.onsite_minimum = 2
    assert not solve(p).variants


def test_personal_minimum_precheck_respects_hard_maximum():
    p = tiny()
    add_item(p, "long")
    t = p.teachers[0]
    t.minimum_mode = "hard"
    t.onsite_minimum = 3
    t.max_per_day = 2
    t.max_per_day_hard = True
    assert any(f.code == "teacher_min_day" for f in precheck(p))
    t.minimum_mode = "soft"
    assert not any(f.code == "teacher_min_day" for f in precheck(p))
    assert solve(p).variants
