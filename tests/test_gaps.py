from scheduler.domain import Assignment, Week
from scheduler.gaps import schedule_gaps

from .helpers import add_item, add_subgroups, tiny


def test_lunch_and_short_course():
    p = tiny()
    p.semester.first_week = Week.EVEN
    rows = []
    for i in (2, 3, 4):
        add_item(p, str(i), teaching_weeks=2 if i == 3 else None)
        rows.append(Assignment(str(i), Week.BOTH, f"1-{i}"))
    gaps = schedule_gaps(p, rows)
    assert {(g.week_number, g.parity, g.kind) for g in gaps} == {
        (n, w, k) for n, w in [(3, "even"), (4, "odd")] for k in ("teacher", "group")
    }
    assert len(gaps) == 4
    assert all((g.minutes, g.lunch_minutes) == (140, 40) for g in gaps)


def test_group_continuously_busy_but_subgroup_waits():
    p = tiny()
    add_subgroups(p, "g1")
    rows = []
    for i, sub in enumerate("abba", 1):
        add_item(p, str(i), subgroups=["g1lab" + sub])
        rows.append(Assignment(str(i), Week.ODD, f"1-{i}"))
    (gap,) = schedule_gaps(p, rows)
    assert gap.subgroups == ("g1laba",)
    assert (gap.minutes, gap.lunch_minutes) == (240, 40)
