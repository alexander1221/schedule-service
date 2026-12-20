import pytest

from scheduler.domain import Assignment, Merge, Pin, Schedule, SyncBlock, Week
from scheduler.precheck import precheck
from scheduler.serialization import problem_from_dict, problem_to_dict
from scheduler.solver import CpSatSolver, SolveParams, Status, cpsat
from scheduler.validator import validate

from .helpers import add_item, add_subgroups, reset, tiny


def solve(p):
    return CpSatSolver().solve(p, SolveParams(time_limit_s=5, workers=1))


@pytest.mark.parametrize("slot", ["3-1", "3-6"])
@pytest.mark.parametrize("online,booking", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("group", ["g1", "g2"])
def test_joint_pavilion_excludes_all_other_classes(monkeypatch, slot, online, booking, group):
    p = tiny(days=[1, 3], n_groups=2, n_teachers=2, room_cap=50)
    add_item(p, "film", groups=["g1", "g2"], pavilion=True)
    add_item(p, "other", teacher="t2", groups=[group], online=online, teacher_in_room=booking)
    p.pins = [Pin("film", Week.BOTH, "3-3"), Pin("other", Week.BOTH, slot)]
    assert "pavilion_day" in {f.code for f in precheck(p)}
    schedule = Schedule(
        [
            Assignment("film", Week.BOTH, "3-3", "r1"),
            Assignment("other", Week.BOTH, slot, None if online and not booking else "r2"),
        ]
    )
    violations = [v for v in validate(p, schedule).hard if v.code == "pavilion_day"]
    assert {v.week for v in violations} == {"odd", "even"}
    assert all(v.slot == slot and set(v.items) == {"film", "other"} for v in violations)
    monkeypatch.setattr(cpsat, "precheck", lambda _: [])
    assert solve(p).status == Status.INFEASIBLE


def test_only_wednesday_and_free_teacher_and_unrelated_group():
    p = tiny(days=[1, 3], n_groups=2, n_teachers=2)
    it = add_item(p, "film", pavilion=True)
    add_item(p, "other", groups=["g2"])
    add_item(p, "same", teacher="t2")
    p.pins = [Pin("other", Week.BOTH, "3-1")]
    assert {s.day for s in p.allowed_slots(it)} == {3}
    schedule = solve(p).variants[0].schedule
    assert validate(p, schedule).ok
    assert next(a.slot_id for a in schedule.assignments if a.item_id == "same").startswith("1-")
    p.pins.append(Pin("film", Week.BOTH, "1-3"))
    assert "pavilion_weekday" in {f.code for f in precheck(p)}
    assert "pavilion_weekday" in {
        v.code for v in validate(p, Schedule([Assignment("film", Week.BOTH, "1-3", "r1")])).hard
    }


@pytest.mark.parametrize("week", [Week.EVEN, Week.ODD])
def test_other_parity_stays_available(week):
    p = tiny(days=[3])
    add_item(p, "film", pavilion=True, n=1)
    add_item(p, "other", n=1)
    p.pins = [Pin("film", week, "3-3"), Pin("other", Week.EVEN if week == Week.ODD else Week.ODD, "3-1")]
    assert validate(p, solve(p).variants[0].schedule).ok


def test_subgroup_excludes_other_subgroup_even_with_different_teacher():
    p = tiny(days=[3], n_teachers=2)
    add_subgroups(p, "g1")
    add_item(p, "film", pavilion=True, subgroups=["g1laba"])
    add_item(p, "other", teacher="t2", subgroups=["g1labb"])
    assert solve(p).status == Status.INFEASIBLE


def test_merged_pavilion_counts_once_and_blocks_each_group():
    p = tiny(days=[1, 3], n_groups=2, room_cap=50)
    add_item(p, "a", pavilion=True)
    add_item(p, "b", groups=["g2"], pavilion=True)
    add_item(p, "other", groups=["g2"])
    p.merges = [Merge("film", ["a", "b"])]
    reset(p)
    schedule = Schedule(
        [Assignment(i, Week.BOTH, "3-3", "r1") for i in ("a", "b")] + [Assignment("other", Week.BOTH, "1-1", "r1")]
    )
    assert validate(p, schedule).ok
    schedule.assignments[-1].slot_id = "3-6"
    assert "pavilion_day" in {v.code for v in validate(p, schedule).hard}


@pytest.mark.parametrize("first", [Week.ODD, Week.EVEN])
def test_short_course_only_blocks_active_parity(first):
    p = tiny(days=[3])
    p.semester.first_week = first
    add_item(p, "film", pavilion=True, teaching_weeks=1)
    add_item(p, "other", n=1)
    p.pins = [Pin("film", Week.BOTH, "3-3"), Pin("other", first, "3-1")]
    assert "pavilion_day" in {f.code for f in precheck(p)}
    p.pins[-1].week = Week.EVEN if first == Week.ODD else Week.ODD
    assert validate(p, solve(p).variants[0].schedule).ok


def test_synchronous_pavilion_is_one_class_for_the_whole_group():
    p = tiny(days=[3], n_teachers=2)
    add_item(p, "a", pavilion=True, headcount=10)
    b = add_item(p, "b", teacher="t2", pavilion=True, headcount=10)
    p.blocks = [SyncBlock("sync", "Съёмка", ["g1"], ["a", "b"])]
    reset(p)
    assert validate(p, solve(p).variants[0].schedule).ok
    b.pavilion = False
    assert "pavilion_block" in {f.code for f in precheck(p)}


def test_pavilion_needs_wednesday_and_in_person_format():
    p = tiny(days=[1])
    add_item(p, "film", pavilion=True, allow_online=True)
    assert {"pavilion_format", "pavilion_weekday"} <= {f.code for f in precheck(p)}


def test_two_separate_pavilion_pairs_are_not_one_joint_session():
    p = tiny(days=[3])
    add_item(p, "a", pavilion=True)
    add_item(p, "b", pavilion=True)
    assert solve(p).status == Status.INFEASIBLE


def test_pavilion_round_trip_and_old_snapshot():
    p = tiny(days=[3])
    it = add_item(p, "a")
    old = problem_to_dict(p)
    assert "pavilion" not in old["problem"]["items"][0]
    assert not problem_from_dict(old).items[0].pavilion
    it.pavilion = True
    assert problem_from_dict(problem_to_dict(p)).items[0].pavilion
