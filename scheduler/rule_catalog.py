"""Обязательные границы и возможные уступки до создания сценария."""

from copy import copy
from dataclasses import dataclass

from . import teacher_limits as tl
from .constraints import CONSTRAINTS, FIRST_LATER_WEEK
from .domain import Problem, VisitAllowance


@dataclass(frozen=True)
class RuleBound:
    rule: str
    days: list[int]
    baseline: int
    max_deviation: int
    limit: int


@dataclass(frozen=True)
class GapBounds:
    minutes: int
    per_day: int
    per_week: int


@dataclass(frozen=True)
class TeacherRules:
    teacher_id: str
    name: str
    departments: list[str]
    first_parity: str
    final_week: int | None
    forbidden: bool
    bounds: list[RuleBound]
    visit_from_week: int | None
    gap_rule: str | None
    draft_maximum: GapBounds | None
    consent_ceiling: GapBounds | None
    protected: list[str]


def teacher_rules(p: Problem, key: str) -> TeacherRules:
    teacher = p.teacher_by_id[key]
    denied = teacher.forbid_allowances
    departments = sorted(
        {
            d.department
            for it in p.items
            if key in it.teacher_ids and (d := p.discipline_by_id.get(it.discipline_id)) and d.department
        }
    )
    bounds = []
    for rule in (*tl.DAILY, *tl.WEEKLY):
        groups: dict[int, list[int]] = {}
        days: list[int | None] = list(p.grid.days) if rule in tl.DAILY else [None]
        for day in days:
            base = tl.baseline(p, key, rule, day)
            if base is not None:
                scope = groups.setdefault(base, [])
                if day is not None:
                    scope.append(day)
        for base, scope in groups.items():
            delta = 0 if denied else CONSTRAINTS[rule].max_deviation
            limit = tl.adjusted_bound(rule, base, delta)
            bounds.append(RuleBound(rule, scope, base, abs(limit - base), limit))

    end = p.semester.final_week
    visit = copy(p)
    visit.teacher_allowances = []
    visit.visit_allowance = VisitAllowance(key, FIRST_LATER_WEEK)
    consent = p.gap_limits.get(key)
    cap = consent.ceiling() if consent else None
    return TeacherRules(
        teacher_id=key,
        name=teacher.name,
        departments=departments,
        first_parity=p.semester.first_week.value,
        final_week=end,
        forbidden=denied,
        bounds=bounds,
        visit_from_week=FIRST_LATER_WEEK if not visit.allowance_error() else None,
        gap_rule=None if denied else (tl.GAP_EXTENSION if cap else tl.GAP_DRAFT),
        draft_maximum=None if denied else GapBounds(tl.MAX_GAP_MINUTES, tl.MAX_GAPS_PER_DAY, tl.MAX_GAPS_PER_WEEK),
        consent_ceiling=GapBounds(cap.minutes, cap.per_day, cap.per_week) if cap else None,
        protected=[rule for rule, spec in CONSTRAINTS.items() if not spec.max_deviation],
    )
