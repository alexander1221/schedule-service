"""Общие операции клиентов REST API для MCP и терминала."""

from typing import Any

from .client import ApiClient, ApiError


def teacher_rules_text(data: dict[str, Any]) -> str:
    parity = "чётная" if data["first_parity"] == "even" else "нечётная"
    lines = [
        f"{data['name']} · №{data['teacher_id']}. Первая неделя {parity}, "
        f"последняя — {data['final_week'] or 'не задана'}."
    ]
    if data["departments"]:
        lines.append("Кафедры — " + ", ".join(data["departments"]))
    if data["forbidden"]:
        lines.append("Личный запрет на отступления.")
    for row in data["bounds"]:
        scope = "дни " + ", ".join(map(str, row["days"])) if row["days"] else "за неделю"
        lines.append(
            f"{row['rule']} ({scope}) — исходно {row['baseline']}, "
            f"предел {row['limit']}, отклонение до {row['max_deviation']}."
        )
    if data["visit_from_week"]:
        lines.append(f"visit_allowance с недели {data['visit_from_week']}, отдельно от teacher_allowances.")
    for key, label in (
        ("consent_ceiling", "Согласовано"),
        ("draft_maximum", "Только сценарий " + str(data["gap_rule"])),
    ):
        if cap := data[key]:
            lines.append(f"{label} — до {cap['minutes']} мин, {cap['per_day']} за день, {cap['per_week']} за неделю.")
    if not data["consent_ceiling"]:
        lines.append("Действующего согласия на окна нет.")
    lines.append("Нельзя ослаблять — " + ", ".join(data["protected"]))
    return "\n".join(lines)


def start_run(
    api: ApiClient,
    semester_id: int,
    teacher_id: int | None = None,
    from_week: int | None = None,
    **options: Any,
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
    if run.get("scenario_id"):
        lines.append(f"Сценарий №{run['scenario_id']} · редакция {run['scenario_revision']} · {run['solver_version']}")
    if rule := run.get("visit_allowance"):
        lines.append(f"Преподаватель {rule['teacher_id']}: с недели {rule['from_week']} разрешена 1 пара вместо 2.")
    for a in run.get("teacher_allowances", []):
        scope = ", ".join(
            filter(None, [f"преподаватель №{a['teacher_id']}" if a.get("teacher_id") else "", a.get("department")])
        )
        if a.get("all_teachers"):
            scope = "Все преподаватели"
        if a.get("group_id"):
            scope = (scope + f", группа №{a['group_id']}").lstrip(", ")
        if a.get("course"):
            scope = (scope + f", курс {a['course']}").lstrip(", ")
        if excluded := a.get("exclude_teacher_ids"):
            scope += ", кроме №" + ", №".join(excluded)
        kind = "расширение пределов" if a["rule"] == "teacher_gap_extension" else "окна без согласия"
        limit = (
            f"{kind}, только черновик · {a['minutes']} мин · {a['per_day']} за день · {a['per_week']} за неделю"
            if a["rule"] in ("teacher_gap_draft", "teacher_gap_extension")
            else f"{a['rule']} · отклонение до {a['deviation']}"
        )
        lines.append(
            f"{scope} · {limit} · "
            f"недели {a['from_week']}–{a.get('to_week') or 'конец'}, {a['parity']}, день {a.get('day') or 'любой'}"
        )
    return lines


def stop_summary(run: dict[str, Any]) -> str:
    state = f"Расчёт {run['id']}: {run['status_label']}"
    if run["status"] == "running" and run["cancel_requested"]:
        return state + " — остановка запрошена, найденное сохранится."
    return state + "."


def diagnosis_text(run: dict[str, Any]) -> str:
    diagnosis = run.get("diagnosis") or {}
    lines = [diagnosis.get("label", ""), run.get("message", "")]
    for index, proposal in enumerate(diagnosis.get("proposals", [])):
        level = "Проверено для правила" if proposal["verification"] == "local" else "Гипотеза"
        lines.append(f"{level} · {proposal['rule']} · {proposal['text']}")
        if "allowance" in proposal or "time_limit_s" in proposal:
            lines.append(
                f"Только по выбору пользователя — create_scenario с proposal_run_id={run['id']}, "
                f"proposal_index={index}. В CLI — scenario-create с --proposal {run['id']} {index}. Копия без запуска."
            )
    return "\n".join(filter(None, lines))


def describe(run: dict[str, Any]) -> str:
    lines = [f"Расчёт {run['id']} · {run['status_label']}", *run_parameters(run)]
    if run.get("status") == "running" and run.get("cancel_requested"):
        lines[0] += " · остановка запрошена"
    rule = run.get("visit_allowance") or run.get("teacher_allowances")
    for vid in run["variant_ids"]:
        score = run.get("variant_scores", {}).get(str(vid))
        lines.append(f"Вариант {vid}" + (f" · штраф {score}" if score is not None else ""))
        if rule and run.get("departures", {}).get(str(vid)) == []:
            lines.append("Уступка не потребовалась")
        for d in run.get("departures", {}).get(str(vid), []):
            prefix = f"{d['rule']} · преподаватель №{d['teacher_id']} · " if d.get("rule") else ""
            day = f", день {d['day']}" if d["day"] else ""
            actual = (
                f"окно {d['actual']} мин, требуется согласие"
                if d.get("rule") == "teacher_gap_draft"
                else f"{d['actual']} из {d['baseline']}"
            )
            if (d.get("rule") or "").startswith("teacher_gap_extension_"):
                unit = {"minutes": "мин", "day": "окон в день", "week": "окон в неделю"}[d["rule"].split("_")[-1]]
                actual = f"{d['actual']} {unit}, согласовано до {d['baseline']}, требуется новое согласие"
            lines.append(f"{prefix}Неделя {d['week']}{day}, слоты {', '.join(d['slots'])}: {actual}")
    return "\n".join([*lines, diagnosis_text(run)]).strip()


def scenario_text(item: dict[str, Any]) -> str:
    opts = item["options"]
    lines = [f"Сценарий №{item['id']} · {item['name']} · редакция {item['revision']} · семестр {item['semester_id']}"]
    if optimization := opts.get("optimization"):
        lines.append("Режим — " + optimization["mode"])
        if levels := optimization.get("lex_levels"):
            lines.extend(f"{i}. {', '.join(level)}" for i, level in enumerate(levels, 1))
    if weights := opts.get("weight_overrides"):
        lines.append("Ручные веса — " + ", ".join(f"{key}={value}" for key, value in weights.items()))
    if item["parent_id"]:
        lines.append(f"Копия сценария №{item['parent_id']}")
    if item["source_changed"]:
        lines.append("Исходные данные семестра изменились после создания сценария")
    lines.extend(
        run_parameters({**opts, "variants_requested": opts["variants"], "workers": opts["workers"] or "по умолчанию"})
    )
    for run in item.get("runs", []):
        changed = " · данные изменились" if run["id"] in item["changed_run_ids"] else ""
        lines.append(f"{run['created_at']}{changed}")
        lines.append(describe(run))
    return "\n".join(lines)


def _consent_text(gap: dict[str, Any]) -> str:
    consent = gap.get("consent")
    if not consent:
        return ""
    if consent["status"] != "granted":
        reason = "согласие отозвано" if consent["status"] == "revoked" else "нет согласия"
        return f" · {reason}, утверждение заблокировано"
    parts = ["согласие действует"]
    for key, label in (("minutes", "минут"), ("day", "окон за день"), ("week", "окон за неделю")):
        limit = consent[key]
        item = f"{label} до {limit['maximum']}"
        if limit["target"] != limit["maximum"]:
            item += f" (цель {limit['target']})"
        if limit["excess"]:
            item += f", превышение на {limit['excess']}"
        parts.append(item)
    return " · " + " · ".join(parts)


def departure_text(report: dict[str, Any], offset: int = 0, limit: int | None = None) -> str:
    rows = report["departures"]
    start = max(0, offset)
    page = rows[start:] if limit is None else rows[start : start + limit]
    lines = [
        f"Отступлений в срезах — {len(rows)}.",
        "Жёстких нарушений нет." if report["ok"] else "Утверждение заблокировано.",
    ]
    lines.extend(v["message"] for v in (report["hard"] if limit is None else report["hard"][:5]))
    for row in page:
        day = f", день {row['day']}" if row["day"] is not None else ""
        slots = ", ".join(row["slots"]) or "нет пар"
        lines.append(
            f"{row['name']}, неделя {row['week']}{day}, слоты {slots}. "
            f"{row['label']} — исходно {row['baseline']}, предел сценария {row['limit']}, "
            f"факт {row['actual']}. {row['reason']}"
        )
    if limit is not None and start + len(page) < len(rows):
        lines.append(f"Продолжение с offset={start + len(page)}")
    return "\n".join(lines)


def gap_report_text(report: dict[str, Any], offset: int = 0, limit: int | None = None) -> str:
    rows = report["gaps"]
    start = max(0, offset)
    lines = [f"Всего окон в срезах {len(rows)}."]
    for key, title in (("hard", "Утверждение блокируют"), ("warnings", "Предупреждения")):
        issues = [v for v in report.get(key, []) if v["code"].startswith("teacher_gap_")]
        if issues:
            lines.append(f"{title} ({len(issues)})")
            lines.extend(v["message"] for v in (issues if limit is None else issues[:5]))
    page = rows[start:] if limit is None else rows[start : start + limit]
    lines.append("На этой странице окон нет." if rows and not page else gaps_text(page))
    return "\n".join(lines)


def gaps_text(rows: list[dict[str, Any]]) -> str:
    return (
        "\n".join(
            f"{g['name']} · неделя {g['week_number']} ({'чётная' if g['parity'] == 'even' else 'нечётная'}), "
            f"день {g['day']}, между парами {g['after_pair']} и {g['before_pair']} — "
            f"{g['minutes']} мин (обед {g['lunch_minutes']} мин)"
            f" · за день {g['day_count']}, за неделю {g['week_count']}" + _consent_text(g)
            for g in rows
        )
        or "Окон нет."
    )
