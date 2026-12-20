"""Пределы обязательных правил преподавателя на участках неизменной нагрузки."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .domain import GapLimits, Problem

GAP_DRAFT = "teacher_gap_draft"
GAP_EXTENSION = "teacher_gap_extension"
GAP_RULES = (GAP_DRAFT, GAP_EXTENSION)
MAX_GAP_MINUTES = 1440
MAX_GAPS_PER_DAY = 12
MAX_GAPS_PER_WEEK = 72
MIN_DAY = "teacher_min_day"
MAX_DAY = "teacher_max_day"
CONSEC = "teacher_max_consec"
MIN_DAYS = "teacher_min_visits"
MAX_DAYS = "teacher_max_visits"
WEEKLY = (MIN_DAYS, MAX_DAYS)
LOWER = (MIN_DAY, MIN_DAYS)
DAILY = (MIN_DAY, MAX_DAY, CONSEC)


@dataclass(frozen=True)
class TeacherAllowance:
    rule: str
    teacher_id: str | None = None
    department: str | None = None
    day: int | None = None
    parity: str = "both"
    from_week: int = 1
    to_week: int | None = None
    deviation: int = 1
    minutes: int | None = None
    per_day: int | None = None
    per_week: int | None = None

    all_teachers: bool = False
    group_id: str | None = None
    course: int | None = None
    exclude_teacher_ids: list[str] = field(default_factory=list, hash=False)

    def selects(self, p: "Problem", teacher: str) -> bool:
        if self.teacher_id is not None and self.teacher_id != teacher:
            return False
        return any(
            teacher in it.teacher_ids
            and (
                not self.department
                or (
                    (disc := p.discipline_by_id.get(it.discipline_id)) is not None
                    and disc.department == self.department
                )
            )
            and (self.group_id is None or self.group_id in p.item_groups(it))
            and (self.course is None or any(p.group_by_id[g].course == self.course for g in p.item_groups(it)))
            for it in p.items
        )

    def targets(self, p: "Problem", teacher: str) -> bool:
        return teacher not in self.exclude_teacher_ids and self.selects(p, teacher)

    def eligible(self, p: "Problem", teacher: str) -> bool:
        if p.teacher_by_id[teacher].forbid_allowances or not self.targets(p, teacher):
            return False
        if self.rule in GAP_RULES:
            return True
        days = [self.day] if self.day is not None or self.rule in WEEKLY else p.grid.days
        return any((baseline(p, teacher, self.rule, day) or 0) > (1 if self.rule in LOWER else 0) for day in days)

    def applies(self, p: "Problem", number: int, day: int | None) -> bool:
        return (
            number >= self.from_week
            and (self.to_week is None or number <= self.to_week)
            and self.parity in ("both", p.week_parity(number).value)
            and self.day in (None, day)
        )


def baseline(p: "Problem", key: str, rule: str, day: int | None) -> int | None:
    t = p.teacher_by_id[key]
    if rule == MIN_DAY:
        value, hard = p.teacher_minimum(key)
    elif rule == MAX_DAY and day is not None:
        value, hard = p.teacher_limit(key, day)
    elif rule == CONSEC:
        value, hard = p.teacher_consecutive_limit(key)
    elif rule == MIN_DAYS:
        value, hard = t.min_visit_days, t.min_visit_days_hard
    elif rule == MAX_DAYS:
        value, hard = t.max_visit_days, t.max_visit_days_hard
    else:
        return None
    return value if hard else None


def allowance_error(p: "Problem") -> str | None:
    from .constraints import CONSTRAINTS

    for a in p.teacher_allowances:
        if a.all_teachers and (a.teacher_id or a.department or a.group_id or a.course is not None):
            return "Для всех преподавателей не задавайте дополнительные фильтры"
        if a.teacher_id and a.exclude_teacher_ids:
            return "Исключения допустимы только при массовом выборе"
        if a.group_id is not None and a.course is not None:
            return "Выберите группу или курс"
        if len(set(a.exclude_teacher_ids)) != len(a.exclude_teacher_ids) or any(
            key not in p.teacher_by_id or not a.selects(p, key) for key in a.exclude_teacher_ids
        ):
            return "Исключения должны быть уникальными и относиться к выбранной нагрузке"
        if a.rule in GAP_RULES:
            if a.all_teachers or a.group_id or a.course is not None or a.exclude_teacher_ids:
                return "Для окон укажите одного преподавателя"
            teacher = p.teacher_by_id.get(a.teacher_id or "")
            if not teacher or a.department or a.day is not None or not a.targets(p, teacher.id):
                return "Для окон укажите одного преподавателя с нагрузкой без фильтра кафедры или дня"
            if teacher.forbid_allowances:
                return f"{teacher.name}: установлен личный запрет на отступления"
            if a.rule == GAP_EXTENSION and teacher.id not in p.gap_limits:
                return "Для расширения пределов требуется действующее согласие"
            if a.rule == GAP_DRAFT and teacher.id in p.gap_limits:
                return "У преподавателя уже есть согласие. Уберите разрешение на несогласованные окна"
            if a.deviation != 1 or any(
                type(value) is not int or not 1 <= value <= maximum
                for value, maximum in (
                    (a.minutes, MAX_GAP_MINUTES),
                    (a.per_day, MAX_GAPS_PER_DAY),
                    (a.per_week, MAX_GAPS_PER_WEEK),
                )
            ):
                return "Укажите пределы окна в минутах, за день и за неделю"
        elif a.rule not in (*DAILY, *WEEKLY) or not 1 <= a.deviation <= CONSTRAINTS[a.rule].max_deviation:
            return "Недопустимое правило или величина отступления"
        if not (a.teacher_id or a.department or a.group_id or a.course is not None or a.all_teachers):
            return "Укажите преподавателя, кафедру, группу, курс или всех преподавателей"
        if a.day is not None and (a.rule in WEEKLY or a.day not in p.grid.days):
            return "День допустим только для дневного правила в сетке семестра"
        end = p.semester.final_week
        if (
            a.from_week < 1
            or (a.to_week is not None and a.to_week < a.from_week)
            or (end is not None and (a.to_week or a.from_week) > end)
        ):
            return "Проверьте границы недель в семестре"
        if not any(a.applies(p, n, a.day) and (end is None or n <= end) for n in (a.from_week, a.from_week + 1)):
            return "В периоде нет недели выбранной чётности"
        if a.rule in GAP_RULES:
            continue
        if a.teacher_id and (teacher := p.teacher_by_id.get(a.teacher_id)) and teacher.forbid_allowances:
            return f"{teacher.name}: установлен личный запрет на отступления"
        if not any(a.eligible(p, t.id) for t in p.teachers):
            return "В выбранной нагрузке нет подходящего обязательного правила без личного запрета"
    return None


def adjusted_bound(rule: str, value: int, delta: int) -> int:
    if value == 0:
        return 0
    return max(1, value - delta) if rule in LOWER else value + delta


class TeacherLimits:
    """Общие границы для предпроверки, модели и независимой проверки назначений."""

    def __init__(self, p: "Problem", key: str):
        self.p = p
        self.key = key
        self.rules = [
            a for a in p.teacher_allowances if not p.teacher_by_id[key].forbid_allowances and a.targets(p, key)
        ]

    def gap_weeks(self, items: set[str]) -> list[int]:
        numbers = {1, 2, *self.p.later_week_samples(items)}
        for a in self.rules:
            if a.rule in GAP_RULES:
                numbers.update((a.from_week, a.from_week + 1))
                if a.to_week is not None:
                    numbers.update((a.to_week + 1, a.to_week + 2))
        return sorted(numbers)

    def draft_limits(self, number: int) -> "GapLimits | None":
        from .domain import GapLimits

        rules = [a for a in self.rules if a.rule in GAP_RULES and a.applies(self.p, number, None)]
        if not rules or any(not (a.minutes and a.per_day and a.per_week) for a in rules):
            return None
        return GapLimits(
            min(a.minutes or 0 for a in rules),
            min(a.per_day or 0 for a in rules),
            min(a.per_week or 0 for a in rules),
        )

    def scoped(self, rule: str) -> bool:
        return any(a.rule == rule for a in self.rules)

    def bound(self, rule: str, value: int, number: int, day: int | None = None) -> int:
        delta = min((a.deviation for a in self.rules if a.rule == rule and a.applies(self.p, number, day)), default=0)
        return adjusted_bound(rule, value, delta)

    def first(self, parity: str) -> int:
        return 1 if self.p.week_parity(1).value == parity else 2

    def periods(self, rule: str) -> list[tuple[int, set[str]]]:
        # Нужна первая неделя каждой чётности после начала и отмены уступки и окончания курса.
        p = self.p
        items = {it.id for it in p.items if self.key in it.teacher_ids and (rule in (MAX_DAY, CONSEC) or it.needs_room)}
        numbers = {1, 2, *p.later_week_samples(items)}
        for a in self.rules:
            if a.rule == rule:
                numbers.update((a.from_week, a.from_week + 1))
                if a.to_week is not None:
                    numbers.update((a.to_week + 1, a.to_week + 2))
        return [
            (n, active)
            for n in sorted(numbers)
            if (active := {i for i in items if p.active_in_week(p.item_by_id[i], n)})
        ]
