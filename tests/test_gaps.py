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


def test_counts_by_day_and_parity():
    p = tiny(days=[1, 2])
    rows = []
    for sid in ("1-1", "1-3", "1-5", "2-1", "2-3"):
        add_item(p, sid)
        rows.append(Assignment(sid, Week.ODD if sid == "2-3" else Week.BOTH, sid))
    gaps = [g for g in schedule_gaps(p, rows) if g.kind == "teacher"]
    assert [(g.day_count, g.week_count) for g in gaps] == [(2, 3), (2, 3), (1, 3), (2, 2), (2, 2)]
    assert gaps[0].minutes == 110 and gaps[0].lunch_minutes == 0


def test_live_review_preserves_limits_and_keeps_student_rows_separate():
    import json
    from dataclasses import asdict
    from pathlib import Path

    from mcp_server.calculations import gap_report_text
    from scheduler.domain import GapLimits, Schedule
    from scheduler.gaps import reviewed_gaps
    from scheduler.validator import validate

    p = tiny()
    rows = []
    for pair in ("2", "4", "6"):
        add_item(p, pair)
        rows.append(Assignment(pair, Week.BOTH, f"1-{pair}", "r1"))
    p.gap_limits["t1"] = GapLimits(110, 1, 2, max_minutes=120, max_per_day=2)
    result = validate(p, Schedule(rows))
    review = reviewed_gaps(p, rows, set())
    teacher = next(g for g in review if g.kind == "teacher")
    assert teacher.consent
    contract = Path(__file__).parents[1] / "frontend/src/gap-consent-contract.json"
    assert asdict(teacher.consent) == json.loads(contract.read_text(encoding="utf-8"))
    assert all(g.consent is None for g in review if g.kind == "group")
    report = {
        "gaps": [asdict(g) for g in review],
        "hard": [asdict(v) for v in result.hard],
        "warnings": [asdict(v) for v in result.warnings],
    }
    text = gap_report_text(report)
    assert "превышение на 20" in text and "Предупреждения" in text and "Утверждение блокируют" in text
    assert "На этой странице окон нет" in gap_report_text(report, 100, 1)
    p.gap_limits.clear()
    for revoked, reason in ((set(), "нет согласия"), ({"t1"}, "согласие отозвано")):
        report = {"gaps": [asdict(g) for g in reviewed_gaps(p, rows, revoked)]}
        assert reason in gap_report_text(report)
