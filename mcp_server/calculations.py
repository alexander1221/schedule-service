"""Общие операции клиентов REST API для MCP и терминала."""

from typing import Any

from .client import ApiClient, ApiError


def start_run(
    api: ApiClient,
    semester_id: int,
    teacher_id: int | None = None,
    from_week: int | None = None,
    **options: int | str | None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {k: v for k, v in options.items() if v is not None}
    # Отсутствие эталона всегда означает новый расчёт, даже если уже есть утверждённый.
    payload.setdefault("reference_variant_id", None)
    if teacher_id is not None or from_week is not None:
        if teacher_id is None or from_week is None:
            raise ApiError("Укажите преподавателя и первую неделю вместе")
        payload["visit_allowance"] = {"teacher_id": str(teacher_id), "from_week": from_week, "minimum": 1}
    return api.post(f"/semesters/{semester_id}/runs", payload)


def run_parameters(run: dict[str, Any]) -> list[str]:
    base = run.get("reference_variant_id")
    lines = [
        f"От варианта {base}" if base else "Новый расчёт",
        f"{run['variants_requested']} × {run['time_limit_s']:g} с",
    ]
    lines.append(
        f"Профиль {run['preset_id'] or 'стандартный'}, ядер {run['workers']}, seed {run['seed']}, "
        f"минимум отличий {run['min_diff']}, название «{run['name_prefix']}»"
    )
    if rule := run.get("visit_allowance"):
        lines.append(f"Преподаватель {rule['teacher_id']}: с недели {rule['from_week']} разрешена 1 пара вместо 2.")
    return lines


def describe(run: dict[str, Any]) -> str:
    lines = [f"Расчёт {run['id']} · {run['status_label']}", *run_parameters(run)]
    rule = run.get("visit_allowance")
    for vid in run["variant_ids"]:
        score = run.get("variant_scores", {}).get(str(vid))
        lines.append(f"Вариант {vid}" + (f" · штраф {score}" if score is not None else ""))
        if rule and run.get("departures", {}).get(str(vid)) == []:
            lines.append("Уступка не потребовалась")
        for d in run.get("departures", {}).get(str(vid), []):
            lines.append(
                f"Неделя {d['week']}, день {d['day']}, слоты {', '.join(d['slots'])}: {d['actual']} из {d['baseline']}"
            )
    return "\n".join([*lines, run["message"]]).strip()
