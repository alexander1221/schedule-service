from copy import copy

from scheduler import teacher_limits as tl
from scheduler.departures import departures
from scheduler.domain import Assignment, GapLimits, Schedule, Week
from scheduler.gaps import reviewed_gaps
from scheduler.validator import validate

from .helpers import add_item, tiny


def test_unused_permission_then_short_course_ends_and_live_consent_changes():
    p = tiny()
    p.teacher_allowances = [tl.TeacherAllowance(tl.GAP_DRAFT, "t1", minutes=140, per_day=1, per_week=1)]
    rows = []
    for pair in (2, 3, 4):
        add_item(p, str(pair))
        rows.append(Assignment(str(pair), Week.BOTH, f"1-{pair}", "r1"))

    def check(limits=None, revoked=False):
        live = copy(p)
        live.teacher_allowances = []
        live.gap_limits = {"t1": limits} if limits else {}
        report = validate(live, Schedule(rows))
        gaps = reviewed_gaps(live, rows, {"t1"} if revoked else set())
        return report.ok, departures(p, report, gaps)

    assert check() == (True, [])
    p.item_by_id["3"].teaching_weeks = 2
    ok, missing = check()
    assert not ok and {d.status for d in missing} == {"missing"}
    assert {d.week for d in missing} == {3, 4}
    minutes = [d for d in missing if d.rule == "teacher_gap_minutes"]
    assert [(d.baseline, d.limit, d.actual) for d in minutes] == [(0, 140, 140)] * 2
    ok, granted = check(GapLimits(140, 1, 1))
    assert ok and {d.status for d in granted} == {"granted"}
    ok, revoked = check(revoked=True)
    assert not ok and {d.status for d in revoked} == {"revoked"}


def test_weekly_gap_row_includes_each_day_once():
    p = tiny(days=[1, 2])
    rows = []
    for sid in ("1-1", "1-3", "1-5", "2-1", "2-3"):
        add_item(p, sid)
        rows.append(Assignment(sid, Week.BOTH, sid, "r1"))
    review = departures(p, validate(p, Schedule(rows)), reviewed_gaps(p, rows, set()))
    weekly = [d for d in review if d.rule == "teacher_gap_per_week"]
    assert len(weekly) == 2
    assert all(d.actual == 3 and d.slots == [a.slot_id for a in rows] for d in weekly)


def test_move_over_scenario_limit_is_blocked():
    p = tiny()
    p.teachers[0].max_per_day, p.teachers[0].max_per_day_hard = 1, True
    p.teacher_allowances = [tl.TeacherAllowance(tl.MAX_DAY, "t1")]
    rows = []
    for pair in (1, 2, 3):
        add_item(p, str(pair))
        rows.append(Assignment(str(pair), Week.BOTH, f"1-{pair}", "r1"))
    report = validate(p, Schedule(rows))
    review = departures(p, report, [])
    assert not report.ok and len(review) == 2
    assert all((d.baseline, d.limit, d.actual, d.status) == (1, 2, 3, "blocked") for d in review)
