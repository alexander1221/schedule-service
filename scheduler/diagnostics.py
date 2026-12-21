"""Итог поиска и качество объяснения — независимые характеристики."""

from typing import Any

from .precheck import Finding
from .solver.base import SolveResult, Status

DATA_ERRORS = {
    "visit_allowance",
    "dup_item",
    "bad_ref",
    "no_teacher",
    "bad_count",
    "alt_odd",
    "pin_ref",
    "pin_slot",
    "pin_week",
    "pin_dup",
    "pin_count",
    "pin_room",
    "no_room_type",
    "no_participants",
    "dup_teacher",
    "block_empty",
    "block_counts",
    "block_pattern",
    "block_merge",
    "merge_small",
    "merge_overlap",
    "merge_mismatch",
    "pc_policy",
    "pavilion_format",
    "pavilion_block",
    "fallback_format",
    "double",
    "visit_range",
}
LABELS = {
    "data_error": "Ошибка исходных данных",
    "infeasible": "Несовместимость доказана",
    "timeout": "Время поиска истекло. Совместимость не установлена",
    "cancelled": "Расчёт остановлен",
    "failed": "Техническая ошибка расчёта",
    "precheck_failed": "Предпроверка выявила ошибки",
}


def precheck_kind(findings: list[Finding]) -> str:
    errors = {f.code for f in findings if f.level == "error"}
    if not errors:
        return ""
    return "data_error" if errors & DATA_ERRORS else "infeasible"


def report(result: SolveResult, seconds: float) -> dict[str, Any]:
    if result.stopped or result.status == Status.CANCELLED:
        return {"kind": "cancelled"}
    if result.status == Status.PRECHECK_FAILED:
        errors = [f for f in result.precheck if f.level == "error"]
        kind = precheck_kind(errors) or "precheck_failed"
        return {
            "kind": kind,
            "conflicts": [{"rule": f.code, "message": f.message, **f.details} for f in errors],
            "proposals": [f.proposal for f in errors if f.proposal] if kind == "infeasible" else [],
        }
    if result.status == Status.INFEASIBLE:
        return {"kind": "infeasible", "cause_search": result.cause_search}
    if result.status == Status.UNKNOWN:
        data: dict[str, Any] = {"kind": "timeout"}
        if 0 < seconds < 7200:
            limit = min(7200, max(10, int(seconds * 2)))
            data["proposals"] = [
                {
                    "rule": "time_limit_s",
                    "participant": "Весь расчёт",
                    "period": "на вариант",
                    "verification": "hypothesis",
                    "time_limit_s": limit,
                    "text": f"Весь расчёт · увеличить время на вариант с {seconds:g} до {limit} с. "
                    "Результат не гарантирован.",
                }
            ]
        return data
    return {}


def describe(status: str, solver_status: str, data: dict[str, Any]) -> dict[str, Any]:
    """Старые запуски не пересчитываем по изменившейся нагрузке."""
    kind = data.get("kind")
    if status == "cancelled":
        kind = "cancelled"
    elif status == "failed" and not kind:
        kind = {"unknown": "timeout", "infeasible": "infeasible", "precheck_failed": "precheck_failed"}.get(
            solver_status, "failed"
        )
    if not kind:
        return {}
    return {**data, "kind": kind, "label": LABELS[kind]}
