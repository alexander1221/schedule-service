from datetime import timedelta

from scheduler import teacher_limits as tl
from scheduler.domain import DayLimit, GapLimits, Week
from scheduler.rule_catalog import teacher_rules

from .helpers import add_item, tiny


def test_catalog_matches_strict_baselines_and_solver_bounds_by_day():
    p = tiny(days=[1, 2, 3])
    add_item(p, "math")
    t = p.teachers[0]
    t.max_per_day, t.max_per_day_hard = 4, True
    t.weekday_limits = {2: DayLimit(2, True), 3: DayLimit(3, False)}
    t.min_visit_days, t.min_visit_days_hard = 2, True
    t.max_visit_days, t.max_visit_days_hard = 3, True
    t.consecutive_mode, t.max_consecutive = "hard", 2
    p.policy.teacher_min_per_day_hard = True
    p.semester.first_week = Week.EVEN
    p.disciplines[0].department = "Кино"
    info = teacher_rules(p, t.id)
    assert info.first_parity == "even" and info.visit_from_week == 3
    assert info.departments == ["Кино"]
    assert {b.rule for b in info.bounds} == set(tl.DAILY + tl.WEEKLY)
    assert [(b.days, b.baseline, b.limit) for b in info.bounds if b.rule == tl.MAX_DAY] == [([1], 4, 6), ([2], 2, 4)]
    for row in info.bounds:
        day = row.days[0] if row.days else None
        p.teacher_allowances = [tl.TeacherAllowance(row.rule, t.id, day=day, deviation=row.max_deviation)]
        assert not p.allowance_error()
        assert tl.TeacherLimits(p, t.id).bound(row.rule, row.baseline, 1, day) == row.limit
    p.teacher_allowances = []
    p.semester.end_date = p.semester.start_date + timedelta(days=4)
    assert teacher_rules(p, t.id).visit_from_week is None


def test_catalog_never_turns_a_draft_into_consent_or_bypasses_a_personal_ban():
    p = tiny()
    add_item(p, "math")
    t = p.teachers[0]
    t.minimum_mode, t.onsite_minimum = "hard", 1
    info = teacher_rules(p, t.id)
    assert info.visit_from_week is None and info.gap_rule == tl.GAP_DRAFT
    assert info.consent_ceiling is None
    assert next(b for b in info.bounds if b.rule == tl.MIN_DAY).max_deviation == 0
    p.gap_limits[t.id] = GapLimits(110, 1, 2, max_minutes=120)
    info = teacher_rules(p, t.id)
    assert info.gap_rule == tl.GAP_EXTENSION
    assert info.consent_ceiling.minutes == 120
    t.forbid_allowances = True
    info = teacher_rules(p, t.id)
    assert info.forbidden and info.gap_rule is None and info.draft_maximum is None
    assert all(not b.max_deviation and b.limit == b.baseline for b in info.bounds)
    assert not p.teacher_allowances and not p.visit_allowance
