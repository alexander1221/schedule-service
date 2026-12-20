"""Сверка отчёта с текущим журналом. Идентификаторы преподавателей из build_problem."""

from collections.abc import Iterable
from dataclasses import dataclass

from scheduler.domain import GapLimits
from scheduler.gaps import Gap
from timetable.models import Semester, TeacherGapDecision


@dataclass(frozen=True)
class GapViolation:
    gap: Gap
    decision_id: int | None
    missing_consent: bool
    excess_minutes: int = 0
    excess_day: int = 0
    excess_week: int = 0


def _latest(semester: Semester) -> dict[str, TeacherGapDecision]:
    latest: dict[str, TeacherGapDecision] = {}
    for decision in TeacherGapDecision.objects.filter(semester=semester).order_by("-pk"):
        latest.setdefault(str(decision.teacher_id), decision)

    return latest


def read_gap_policy(semester: Semester) -> tuple[dict[str, GapLimits], set[str]]:
    """Один срез журнала для проверки и пояснений к ней."""
    latest = _latest(semester)
    limits = {
        teacher: GapLimits(row.minutes, row.per_day, row.per_week, row.max_minutes, row.max_per_day, row.max_per_week)
        for teacher, row in latest.items()
        if row.granted
    }
    return limits, {teacher for teacher, row in latest.items() if not row.granted}


def current_gap_limits(semester: Semester) -> dict[str, GapLimits]:
    return read_gap_policy(semester)[0]


def teacher_gap_violations(semester: Semester, gaps: Iterable[Gap]) -> list[GapViolation]:
    latest = _latest(semester)
    violations = []
    for gap in gaps:
        if gap.kind != "teacher":
            continue
        current = latest.get(gap.entity_id)
        if current is None or not current.granted:
            violations.append(GapViolation(gap, current.pk if current else None, True))
            continue
        assert current.minutes and current.per_day and current.per_week
        minutes = max(0, gap.minutes - (current.max_minutes or current.minutes))
        day = max(0, gap.day_count - (current.max_per_day or current.per_day))
        week = max(0, gap.week_count - (current.max_per_week or current.per_week))
        if minutes or day or week:
            violations.append(GapViolation(gap, current.pk, False, minutes, day, week))
    return violations
