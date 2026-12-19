from scheduler.domain import Assignment, Schedule, SyncBlock, Week, WeekPattern
from scheduler.precheck import precheck
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.validator import validate

from .helpers import add_item, tiny
from .test_solver import solve


def test_neutral_exception_opens_only_even_week_and_survives_snapshot():
    p = tiny()
    add_item(p, "a", n=1)
    t = p.teachers[0]
    t.prefs = {s.id: -2 for s in p.slots}
    t.even_prefs = {"1-2": 0}
    data = problem_to_dict(p)
    restored = problem_from_dict(data)
    a = solve(restored).variants[0].schedule.assignments[0]
    assert (a.week, a.slot_id) == (Week.EVEN, "1-2")
    wrong = Schedule([Assignment("a", Week.ODD, "1-2", "r1")])
    assert any(v.code == "teacher_forbidden" for v in validate(restored, wrong).hard)
    for field in ("even_prefs", "odd_prefs"):
        del data["problem"]["teachers"][0][field]
    assert problem_from_dict(data).teacher_pref("t1", "1-2", Week.EVEN) == -2


def test_weekly_pair_requires_shared_slot():
    p = tiny()
    add_item(p, "a")
    t = p.teachers[0]
    t.prefs = {s.id: -2 for s in p.slots}
    t.odd_prefs = {"1-1": 0}
    t.even_prefs = {"1-2": 0}
    assert any(f.code == "weekly_slots" for f in precheck(p))
    assert not solve(p).variants
    t.even_prefs["1-1"] = 0
    assert solve(p).variants[0].schedule.assignments[0].slot_id == "1-1"


def test_alternate_pair_must_fit_same_week_and_format():
    p = tiny()
    add_item(p, "a", week_pattern=WeekPattern.ALT_WEEK)
    t = p.teachers[0]
    t.prefs = {s.id: -2 for s in p.slots}
    t.odd_prefs = {"1-1": 0, "1-2": -3}
    t.even_prefs = {"1-2": 0}
    assert any(f.code == "alt_no_pair" for f in precheck(p))
    t.even_prefs["1-1"] = 1
    assert {a.week for a in solve(p).variants[0].schedule.assignments} == {Week.EVEN}


def test_block_teachers_must_share_the_same_parity():
    p = tiny(n_teachers=2)
    add_item(p, "a", n=1, groups=[])
    add_item(p, "b", n=1, teacher="t2", groups=[])
    p.blocks.append(SyncBlock("english", "English", ["g1"], ["a", "b"]))
    for teacher in p.teachers:
        teacher.prefs = {s.id: -2 for s in p.slots}
    p.teachers[0].odd_prefs["1-1"] = 0
    p.teachers[1].even_prefs["1-1"] = 0
    assert not p.allowed_slots(p.items[0])
    p.teachers[1].odd_prefs["1-1"] = 0
    assert {a.week for a in solve(p).variants[0].schedule.assignments} == {Week.ODD}


def test_blink_prefers_week_with_better_rating():
    p = tiny()
    add_item(p, "a", n=1)
    t = p.teachers[0]
    t.prefs = {s.id: -2 for s in p.slots}
    t.odd_prefs["1-2"] = -1
    t.even_prefs["1-2"] = 2
    assert solve(p).variants[0].schedule.assignments[0].week == Week.EVEN
