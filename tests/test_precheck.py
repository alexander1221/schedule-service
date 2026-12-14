from scheduler.domain import Merge, SyncBlock
from scheduler.precheck import precheck

from .helpers import add_item, reset, tiny


def errors(p):
    return {f.code: f.message for f in precheck(p) if f.level == "error"}


def test_teacher_capacity_human_message():
    p = tiny(days=[1, 2, 3])
    for d in (1, 2, 3):
        p.teachers[0].prefs.update({f"{d}-{i}": -2 for i in range(3, 8)})  # 6 слотов в неделю
    add_item(p, "i1", n=8)
    add_item(p, "i2", n=8, disc="d2")
    e = errors(p)
    assert "teacher_capacity" in e
    assert "16 пар" in e["teacher_capacity"] and "по 6 в неделю" in e["teacher_capacity"]


def test_room_too_small():
    p = tiny(room_cap=10)
    add_item(p, "i1")
    assert "room_too_small" in errors(p)


def test_block_without_common_slot():
    p = tiny(n_groups=2, n_teachers=2)
    add_item(p, "e1", teacher="t1", groups=[], headcount=10)
    add_item(p, "e2", teacher="t2", groups=[], headcount=10)
    p.teachers[0].prefs.update({f"1-{i}": -2 for i in range(1, 5)})
    p.teachers[1].prefs.update({f"1-{i}": -2 for i in range(4, 8)})
    p.blocks.append(SyncBlock("b", "Англ", ["g1", "g2"], ["e1", "e2"]))
    reset(p)
    assert "block_no_slot" in errors(p)


def test_mixed_format_block_checks_each_teachers_own_lesson():
    p = tiny(n_teachers=2)
    remote = add_item(p, "remote", teacher="t1", groups=[], online=True, headcount=10)
    onsite = add_item(p, "onsite", teacher="t2", groups=[], headcount=10)
    p.blocks.append(SyncBlock("b", "Английский", ["g1"], ["remote", "onsite"]))
    reset(p)
    p.teachers[0].prefs["1-1"] = -3
    assert "1-1" in {s.id for s in p.allowed_slots(onsite)}
    p.teachers[1].prefs["1-1"] = -3
    assert "1-1" not in {s.id for s in p.allowed_slots(remote)}


def test_block_same_teacher_twice():
    p = tiny(n_groups=1, n_teachers=1)
    add_item(p, "e1", groups=[], headcount=10)
    add_item(p, "e2", groups=[], headcount=10)
    p.blocks.append(SyncBlock("b", "Англ", ["g1"], ["e1", "e2"]))
    reset(p)
    assert "block_teacher" in errors(p)


def test_clean_problem_has_no_errors():
    p = tiny()
    add_item(p, "i1")
    assert errors(p) == {}


def test_joint_slots_for_two_groups_of_one_teacher():
    p = tiny(days=[1, 2, 3], n_groups=2)
    for group in p.groups:
        group.prefs_override = {s.id: -2 for s in p.slots if s.day == 3 or s.pair == 7}
    for group in p.groups:
        add_item(p, group.id, groups=[group.id], n=14)
    add_item(p, "extra", groups=["g1"], n=1)
    assert "joint_slot_capacity" in errors(p)
    for group in p.groups:
        group.prefs_override.clear()
    assert "joint_slot_capacity" not in errors(p)


def test_group_lessons_compete_for_same_teachers_slots():
    p = tiny(n_teachers=2)
    for t in p.teachers:
        t.prefs = {s.id: -2 for s in p.slots if s.pair != 1}
        add_item(p, t.id, teacher=t.id)
    assert "joint_slot_capacity" in errors(p)


def test_optional_merge_can_share_the_only_common_slot():
    p = tiny(n_groups=2)
    for g in p.groups:
        g.prefs_override = {s.id: -2 for s in p.slots if s.pair != 1}
        add_item(p, g.id, groups=[g.id])
    p.merges.append(Merge("shared", ["g1", "g2"]))
    reset(p)
    assert errors(p) == {}


def test_extra_pair_can_use_week_after_short_lesson_ends():
    p = tiny(n_groups=2)
    for g in p.groups:
        g.prefs_override = {s.id: -2 for s in p.slots if s.pair != 1}
    add_item(p, "short", groups=["g1"], teaching_weeks=1)
    add_item(p, "extra", groups=["g2"], n=1)
    assert errors(p) == {}
