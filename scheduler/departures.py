"""Фактические отступления варианта или предварительного переноса."""

from dataclasses import dataclass
from typing import Literal

from . import teacher_limits as tl
from .domain import Problem
from .gaps import ReviewedGap
from .validator import Report

LABELS = {
    tl.MIN_DAY: "Минимум очных пар",
    tl.MAX_DAY: "Максимум пар за день",
    tl.CONSEC: "Максимум пар подряд",
    tl.MIN_DAYS: "Минимум дней приезда",
    tl.MAX_DAYS: "Максимум дней приезда",
}


@dataclass(frozen=True)
class Departure:
    teacher_id: str
    name: str
    week: int
    day: int | None
    slots: list[str]
    rule: str
    label: str
    baseline: int
    limit: int
    actual: int
    status: Literal["allowed", "blocked", "granted", "missing", "revoked"]
    reason: str


def departures(snapshot: Problem, report: Report, gaps: list[ReviewedGap]) -> list[Departure]:
    rows = []
    for blocked, entries in ((False, report.departures), (True, report.blocked_departures)):
        for item in entries:
            key, week, day = item["teacher_id"], item["week"], item["day"]
            rule = item.get("rule", tl.MIN_DAY)
            base = item["baseline"]
            if "rule" in item:
                limit = tl.TeacherLimits(snapshot, key).bound(rule, base, week, day)
            else:
                limit = snapshot.period_minimum("teacher", key, week, base)
            rows.append(
                Departure(
                    key,
                    snapshot.teacher_by_id[key].name,
                    week,
                    day,
                    item["slots"],
                    rule,
                    LABELS[rule],
                    base,
                    limit,
                    item["actual"],
                    "blocked" if blocked else "allowed",
                    "Нарушен предел сценария" if blocked else "Разрешено сценарием",
                )
            )

    boundaries: dict[tuple[str, int, int | None], list[str]] = {}
    for gap in gaps:
        if gap.consent is not None:
            for scope in (gap.day, None):
                slots = boundaries.setdefault((gap.entity_id, gap.week_number, scope), [])
                for pair in (gap.after_pair, gap.before_pair):
                    slot = f"{gap.day}-{pair}"
                    if slot not in slots:
                        slots.append(slot)
    for gap in gaps:
        consent = gap.consent
        if consent is None:
            continue
        key, week = gap.entity_id, gap.week_number
        original = snapshot.gap_limits.get(key)
        ceiling = original.ceiling() if original else None
        draft = tl.TeacherLimits(snapshot, key).draft_limits(week) or ceiling
        for field, label, actual, live in (
            ("minutes", "Окно, мин", gap.minutes, consent.minutes),
            ("per_day", "Окон за день", gap.day_count, consent.day),
            ("per_week", "Окон за неделю", gap.week_count, consent.week),
        ):
            day = None if field == "per_week" else gap.day
            if field == "minutes":
                edges = [f"{gap.day}-{gap.after_pair}", f"{gap.day}-{gap.before_pair}"]
            else:
                edges = boundaries.pop((key, week, day), [])
                if not edges:
                    continue
            base = getattr(ceiling, field, 0)
            limit = getattr(draft, field, 0)
            if actual <= base and actual <= limit and live and not live.excess:
                continue
            status: Literal["granted", "missing", "revoked", "blocked"] = consent.status
            if live and live.excess:
                status = "blocked"
                reason = f"Действующий предел {live.maximum}, превышение на {live.excess}"
            elif status == "granted":
                reason = "В пределах действующего согласия"
            elif status == "revoked":
                reason = "Согласие отозвано"
            else:
                reason = "Нет согласия преподавателя"
            if actual > limit:
                reason += ". Превышен предел исходного сценария"
            rows.append(
                Departure(
                    key,
                    gap.name,
                    week,
                    day,
                    edges,
                    f"teacher_gap_{field}",
                    label,
                    base,
                    limit,
                    actual,
                    status,
                    reason,
                )
            )
    return rows
