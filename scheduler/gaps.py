"""Окна в реальном времени по составам студентов и периодам нагрузки."""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from itertools import pairwise
from typing import Literal

from .domain import Assignment, Problem, Slot, weeks_of
from .teacher_limits import TeacherLimits


@dataclass(frozen=True)
class Gap:
    kind: str
    entity_id: str
    name: str
    subgroups: tuple[str, ...]
    week_number: int
    parity: str
    day: int
    after_pair: int
    before_pair: int
    minutes: int
    lunch_minutes: int
    day_count: int = 0
    week_count: int = 0


@dataclass(frozen=True)
class GapBound:
    target: int
    maximum: int
    excess: int


@dataclass(frozen=True)
class GapReview:
    status: Literal["missing", "revoked", "granted"]
    minutes: GapBound | None = None
    day: GapBound | None = None
    week: GapBound | None = None


@dataclass(frozen=True)
class ReviewedGap(Gap):
    consent: GapReview | None = None


def reviewed_gaps(p: Problem, assignments: list[Assignment], revoked: set[str]) -> list[ReviewedGap]:
    """Проверка по действующим решениям без временных разрешений сценария."""

    def bound(actual: int, target: int, maximum: int) -> GapBound:
        return GapBound(target, maximum, max(0, actual - maximum))

    rows = []
    for gap in schedule_gaps(p, assignments):
        review = None
        if gap.kind == "teacher":
            limits = p.gap_limits.get(gap.entity_id)
            if limits is None:
                review = GapReview("revoked" if gap.entity_id in revoked else "missing")
            else:
                cap = limits.ceiling()
                review = GapReview(
                    "granted",
                    bound(gap.minutes, limits.minutes, cap.minutes),
                    bound(gap.day_count, limits.per_day, cap.per_day),
                    bound(gap.week_count, limits.per_week, cap.per_week),
                )
        rows.append(ReviewedGap(**asdict(gap), consent=review))
    return rows


def schedule_gaps(p: Problem, assignments: list[Assignment], *, teachers_only: bool = False) -> list[Gap]:
    """По одному срезу каждой чётности при изменении состава занятий."""
    audiences: dict[tuple[str, str, tuple[str, ...]], list[Assignment]] = defaultdict(list)
    for a in assignments:
        item = p.item_by_id.get(a.item_id)
        if not item or a.slot_id not in p.grid.slot_by_id:
            continue
        for tid in item.teacher_ids:
            audiences["teacher", tid, ()].append(a)
        if teachers_only:
            continue
        whole, subs = p.occupancy(item)
        for gid in set(whole) | {p.subgroup_by_id[s].group_id for s in subs}:
            for cell in p.group_cells(gid):
                if gid in whole or set(subs).intersection(cell):
                    audiences["group", gid, cell].append(a)

    gaps: list[Gap] = []
    for (kind, key, cell), rows in sorted(audiences.items()):
        name = p.teacher_by_id[key].name if kind == "teacher" else p.group_by_id[key].name
        if cell:
            name += " · " + " / ".join(p.subgroup_by_id[s].name for s in cell)
        ids = {a.item_id for a in rows}
        numbers = (
            TeacherLimits(p, key).gap_weeks(ids) if kind == "teacher" else sorted({1, 2, *p.later_week_samples(ids)})
        )
        for number in numbers:
            parity = p.week_parity(number)
            period: list[Gap] = []
            days: dict[int, set[Slot]] = defaultdict(set)
            for a in rows:
                if parity in weeks_of(a.week) and p.active_in_week(p.item_by_id[a.item_id], number):
                    slot = p.grid.slot_by_id[a.slot_id]
                    days[slot.day].add(slot)
            for day, slots in sorted(days.items()):
                for left, right in pairwise(sorted(slots, key=lambda s: s.index)):
                    if right.index == left.index + 1:
                        continue
                    # В сетке нет метки обеда. Показываем только стандартный
                    # интервал, если это действительно перемена сетки.
                    lunch = sum(
                        b.start_min - a.end_min
                        for a, b in pairwise(p.grid.day_slots(day))
                        if left.index <= a.index < b.index <= right.index and (a.end_min, b.start_min) == (860, 900)
                    )
                    period.append(
                        Gap(
                            kind,
                            key,
                            name,
                            cell,
                            number,
                            parity.value,
                            day,
                            left.pair,
                            right.pair,
                            right.start_min - left.end_min,
                            lunch,
                        )
                    )
            counts = Counter(g.day for g in period)
            gaps.extend(replace(g, day_count=counts[g.day], week_count=len(period)) for g in period)
    return gaps


def gap_metrics(p: Problem, assignments: list[Assignment]) -> dict[str, dict[str, int]]:
    """Обезличенные суммы по срезам, без ФИО и названий групп."""
    gaps = schedule_gaps(p, assignments)
    result = {}
    for kind in ("teacher", "group"):
        rows = [g for g in gaps if g.kind == kind]
        result[kind] = dict(
            count=len(rows),
            minutes=sum(g.minutes for g in rows),
            longest=max((g.minutes for g in rows), default=0),
            with_lunch=sum(g.lunch_minutes > 0 for g in rows),
        )
    return result
