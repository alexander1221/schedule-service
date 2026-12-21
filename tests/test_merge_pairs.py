"""Выбор двух групп внутри разрешённого объединения (#14)."""

from itertools import combinations

import pytest

from scheduler.criteria import Crit, WeightProfile
from scheduler.domain import Assignment, Merge, Pin, Room, Schedule, Week
from scheduler.precheck import precheck
from scheduler.reports import teacher_hours
from scheduler.solver import CpSatSolver, SolveParams, Status, cpsat
from scheduler.validator import validate

from .helpers import add_item, reset, tiny


def candidates(slots=2, capacity=60):
    p = tiny(n_groups=3, rooms=1, room_cap=capacity)
    for i in range(1, 4):
        add_item(p, f"i{i}", groups=[f"g{i}"])
    p.merges = [Merge("m", ["i1", "i2", "i3"])]
    p.teachers[0].prefs = {s.id: -2 for s in p.slots if s.pair > slots}
    reset(p)
    return p


def solve(p, **kwargs):
    return CpSatSolver().solve(p, SolveParams(time_limit_s=5, workers=1, **kwargs))


@pytest.mark.parametrize("single", [0, 1, 2])
def test_pair_chosen_by_capacity_and_hours_preserved(single):
    p = candidates(capacity=40)
    p.policy.check_capacity = True
    p.groups[single].size = 24
    assert "merge_room" not in {f.code for f in precheck(p)}
    result = solve(p)
    assert result.status == Status.OPTIMAL
    variant = result.variants[0]
    assert variant.breakdown[Crit.MERGE_USED] == 1
    assignments = variant.schedule.by_item()
    alone = assignments.pop(p.items[single].id)[0]
    a, b = [rows[0] for rows in assignments.values()]
    assert a.slot_id == b.slot_id != alone.slot_id
    assert a.room_id == b.room_id == "r1"
    row = teacher_hours(p, variant.schedule)[0]
    assert (row.pairs_actual, row.hours_actual, row.hours_tabel) == (4, 8, 12)
    assert sorted((group, hours) for _, group, _, hours in row.lines) == [("Г-1", 4), ("Г-2", 4), ("Г-3", 4)]


def test_pinned_member_stays_separate_without_blocking_others():
    p = candidates()
    p.pins = [Pin("i2", Week.BOTH, "1-1", "r1")]
    result = solve(p)
    assert result.variants
    rows = result.variants[0].schedule.by_item()
    assert rows["i2"][0].slot_id == "1-1"
    assert rows["i1"][0].slot_id == rows["i3"][0].slot_id == "1-2"


def test_triple_forbidden_even_without_capacity_limit(monkeypatch):
    p = candidates(slots=1)
    p.policy.check_capacity = False
    triple = Schedule([Assignment(it.id, Week.BOTH, "1-1", "r1") for it in p.items])
    assert "merge_size" in {v.code for v in validate(p, triple).hard}
    assert "teacher_capacity" in {f.code for f in precheck(p)}
    monkeypatch.setattr(cpsat, "precheck", lambda _: [])
    assert solve(p).status == Status.INFEASIBLE


def test_joint_capacity_counts_only_pairs_inside_the_conflict():
    p = tiny(n_groups=5, rooms=1, room_cap=60)
    for g in p.groups:
        add_item(p, g.id, groups=[g.id])
    p.merges = [Merge("first", ["g1", "g2", "g3"]), Merge("other", ["g4", "g5"])]
    for g in p.groups[:3]:
        g.prefs_override = {s.id: -2 for s in p.slots if s.pair > 1}
    reset(p)
    (finding,) = [f for f in precheck(p) if f.code == "joint_slot_capacity"]
    details = finding.details
    assert (details["required"], details["available"], details["deficit"]) == (6, 4, 2)
    witness = details["witness"]
    assert set(witness["items"]) == {"g1", "g2", "g3"}
    assert (witness["required"], witness["available"]) == (4, 2)
    assert finding.proposal["verification"] == "hypothesis"
    p.groups[2].prefs_override.clear()
    assert "joint_slot_capacity" not in {f.code for f in precheck(p)}


def test_rebuild_keeps_selected_pair():
    p = candidates(slots=3)
    ref = Schedule([Assignment(it.id, Week.BOTH, "1-1" if it.id == "i2" else "1-2", "r1") for it in p.items])
    profile = WeightProfile(weights={Crit.CHANGES: 1000, Crit.MERGE_USED: 1})
    v = solve(p, reference=ref, profile=profile).variants[0]
    assert v.breakdown[Crit.CHANGES] == 0
    assert v.objective == v.total == 1


def test_min_diff_counts_assignments_when_the_pair_changes():
    result = solve(candidates(), variants=6, min_diff=2)
    placements = [{(a.item_id, a.slot_id, a.week) for a in v.schedule.assignments} for v in result.variants]
    assert len(placements) >= 2
    for left, right in combinations(placements, 2):
        assert len(left - right) >= 2


def test_min_diff_cannot_exceed_the_number_of_assignments():
    assert len(solve(candidates(), variants=2, min_diff=4).variants) == 1


def test_no_merge_when_all_fit_or_no_pair_fits():
    p = candidates(slots=3)
    for capacity in (60, 30):
        p.rooms[0].capacity = capacity
        v = solve(p).variants[0]
        assert v.breakdown[Crit.MERGE_USED] == 0
        assert len({a.slot_id for a in v.schedule.assignments}) == 3


def test_only_common_slot_and_room_are_used():
    p = candidates()
    p.rooms.append(Room("r2", "102", 60, "reg"))
    p.items[0].required_room_id = "r1"
    p.items[1].required_room_id = "r2"
    p.groups[2].prefs_override = {"1-1": -2}
    p.groups[0].prefs_override = {"1-2": -2}
    v = solve(p).variants[0]
    rows = v.schedule.by_item()
    assert rows["i1"][0].slot_id == "1-1"
    for iid in ("i2", "i3"):
        assert (rows[iid][0].slot_id, rows[iid][0].room_id) == ("1-2", "r2")


def test_pair_can_switch_online_only_with_both_permissions():
    p = candidates(capacity=30)
    p.policy.check_capacity = True
    p.policy.format_gap_min = 0
    p.items[0].allow_online = True
    assert not solve(p).variants
    p.items[1].allow_online = True
    v = solve(p).variants[0]
    assert v.objective == v.total
    assert {a.item_id for a in v.schedule.assignments if a.online_fallback} == {"i1", "i2"}


def test_four_candidates_cannot_form_two_pairs_in_one_merge():
    p = tiny(n_groups=4, rooms=1, room_cap=80)
    for g in p.groups:
        add_item(p, g.id, groups=[g.id])
    p.merges = [Merge("m", [it.id for it in p.items])]
    p.teachers[0].prefs = {s.id: -2 for s in p.slots if s.pair > 3}
    reset(p)
    v = solve(p).variants[0]
    assert len({a.slot_id for a in v.schedule.assignments}) == 3
    invalid = Schedule([Assignment(g.id, Week.BOTH, f"1-{1 + i // 2}", "r1") for i, g in enumerate(p.groups)])
    assert "merge_pair" in {x.code for x in validate(p, invalid).hard}


def test_no_pair_for_repeated_group_or_missing_candidate():
    p = candidates()
    for it in p.items:
        it.group_ids = ["g1"]
    assert not list(p.merge_pairs(p.merges[0]))
    assert "teacher_capacity" in {x.code for x in precheck(p)}
    p.merges[0].item_ids.append("missing")
    assert "bad_ref" in {x.code for x in precheck(p)}


def test_fixed_stream_of_three_is_preserved_and_cannot_absorb_another_group():
    p = tiny(n_groups=4, rooms=1, room_cap=100)
    add_item(p, "stream", groups=["g1", "g2", "g3"])
    add_item(p, "other", groups=["g4"])
    p.merges = [Merge("m", ["stream", "other"])]
    reset(p)
    v = solve(p).variants[0]
    assert len({a.slot_id for a in v.schedule.assignments}) == 2
    assert teacher_hours(p, v.schedule)[0].hours_tabel == 16
    invalid = Schedule([Assignment(it.id, Week.BOTH, "1-1", "r1") for it in p.items])
    assert "merge_groups" in {x.code for x in validate(p, invalid).hard}


def test_pinned_or_partially_merged_lesson_rejected_on_manual_move():
    p = candidates(slots=5)
    rows = [Assignment(it.id, Week.BOTH, "1-1" if it.id == "i3" else "1-2", "r1") for it in p.items]
    p.pins = [Pin("i1", Week.BOTH, "1-2")]
    assert "merge_pin" in {v.code for v in validate(p, Schedule(rows)).hard}
    p.pins.clear()
    for it in p.items:
        it.pairs_per_cycle = 3
    rows.extend(Assignment(it.id, Week.ODD, f"1-{idx}", "r1") for idx, it in enumerate(p.items, 3))
    assert "merge_partial" in {v.code for v in validate(p, Schedule(rows)).hard}


def test_rebuild_counts_only_actual_moves_when_pair_changes():
    p = candidates()
    ref = Schedule([Assignment(it.id, Week.BOTH, "1-2" if it.id == "i3" else "1-1", "r1") for it in p.items])
    p.pins = [Pin("i1", Week.BOTH, "1-1")]
    profile = WeightProfile(weights={Crit.CHANGES: 1000, Crit.MERGE_USED: 1})
    v = solve(p, reference=ref, profile=profile).variants[0]
    assert v.breakdown[Crit.CHANGES] == 1
    assert v.objective == v.total == 1001


def test_pair_is_the_same_for_weekly_and_alternating_lessons():
    p = candidates(slots=3)
    for it in p.items:
        it.pairs_per_cycle = 3
    p.pins = [Pin("i1", Week.ODD, "1-3")]
    v = solve(p).variants[0]
    assignments = v.schedule.by_item()
    times = {key: {(a.slot_id, a.week, a.room_id) for a in rows} for key, rows in assignments.items()}
    assert times["i1"] != times["i2"] == times["i3"]
    assert v.breakdown[Crit.MERGE_USED] == 1
    assert teacher_hours(p, v.schedule)[0].hours_tabel == 18


def test_pavilion_pair_and_single_stay_on_wednesday():
    p = tiny(days=[1, 3], n_groups=3, rooms=1, room_cap=60)
    for i in range(1, 4):
        add_item(p, f"i{i}", groups=[f"g{i}"], pavilion=True)
    p.merges = [Merge("m", ["i1", "i2", "i3"])]
    p.teachers[0].prefs = {s.id: -2 for s in p.slots if s.pair > 2}
    reset(p)
    v = solve(p).variants[0]
    assert v.breakdown[Crit.MERGE_USED] == 1
    assert {a.slot_id for a in v.schedule.assignments} == {"3-1", "3-2"}
