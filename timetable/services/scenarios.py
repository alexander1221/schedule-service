"""Данные семестра фиксируем при постановке сценария в очередь."""

import hashlib
import json
from dataclasses import replace
from typing import Any

import ortools

from scheduler import __version__
from scheduler.criteria import Crit, Mode
from scheduler.domain import VisitAllowance
from scheduler.serialization import problem_to_dict, schedule_to_dict, to_jsonable
from scheduler.teacher_limits import TeacherAllowance

from .. import models as m
from .problem import build_problem
from .variants import default_preset, load_variant, profile_from_preset


def digest(source: dict[str, Any]) -> str:
    # Сохранённые до миграции 0020 сценарии не должны сообщать об изменении
    # нагрузки только из-за новых полей с пустыми значениями.
    problem = source["problem"].copy()
    if not problem.get("gap_limits"):
        problem.pop("gap_limits", None)
    if not problem.get("teacher_allowances"):
        problem.pop("teacher_allowances", None)
    for collection, optional in (("teachers", "forbid_allowances"), ("disciplines", "department")):
        problem[collection] = [
            {key: value for key, value in row.items() if key != optional or value} for row in problem[collection]
        ]
    normalized = {**source, "problem": problem}
    return hashlib.sha256(json.dumps(normalized, sort_keys=True).encode()).hexdigest()


def current_digest(semester: m.Semester) -> str | None:
    try:
        return digest(problem_to_dict(build_problem(semester)))
    except ValueError:
        # Даже при неполной нагрузке история должна оставаться доступной.
        return None


def solver_version() -> str:
    return f"scheduler {__version__}, OR-Tools {ortools.__version__}"


class StaleProposal(ValueError):
    """После диагностики изменились условия семестра."""


def prepare(
    semester: m.Semester, options: dict[str, Any], *, include_scope: bool = False, expected_digest: str = ""
) -> tuple[dict[str, Any], m.WeightPreset | None, m.ScheduleVariant | None]:
    problem = build_problem(semester)
    source = problem_to_dict(problem)
    source_digest = digest(source)
    if expected_digest and source_digest != expected_digest:
        raise StaleProposal("Нагрузка изменилась. Повторите расчёт перед созданием копии")
    if rule := options["visit_allowance"]:
        problem.visit_allowance = VisitAllowance(**rule)
    problem.teacher_allowances = [TeacherAllowance(**a) for a in options.get("teacher_allowances", [])]
    if error := problem.allowance_error():
        raise ValueError(error)
    preset_id = options["preset_id"]
    preset = default_preset() if preset_id is None else m.WeightPreset.objects.filter(pk=preset_id).first()
    if preset_id is not None and not preset:
        raise ValueError("Профиль не найден")
    ref = None
    if options["reference_variant_id"] is not None:
        ref = semester.variants.filter(pk=options["reference_variant_id"]).first()
        if not ref:
            raise ValueError("Эталонный вариант не найден в семестре")
    base = profile_from_preset(preset)
    overrides = {Crit(k): v for k, v in options.get("weight_overrides", {}).items()}
    optimization = options.get("optimization") or {}
    mode = Mode(optimization.get("mode", base.mode))
    levels = optimization.get("lex_levels")
    profile = replace(
        base,
        mode=mode,
        lex_levels=[[Crit(c) for c in level] for level in levels] if levels is not None else base.lex_levels,
        weights={**base.weights, **overrides},
    )
    snapshot = {
        "source": source,
        "digest": source_digest,
        "version": solver_version(),
        "profile": to_jsonable(profile),
        "base_mode": base.mode.value,
        "base_levels": to_jsonable(base.slot_levels()),
        "effective_levels": to_jsonable(profile.slot_levels()),
        "base_weights": to_jsonable(base.weights),
        "reference": schedule_to_dict(load_variant(ref)[1]) if ref else None,
        "options": options,
    }
    if include_scope:
        snapshot["scope"] = {
            "groups": [{"id": g.id, "name": g.name, "course": g.course} for g in problem.groups],
            "eligible_teacher_ids": [
                [t.id for t in problem.teachers if rule.eligible(problem, t.id)] for rule in problem.teacher_allowances
            ],
            "first_parity": problem.week_parity(1).value,
            "final_week": problem.semester.final_week,
            "pin_count": len(problem.pins),
            "reference_name": ref.name if ref else None,
        }
    return snapshot, preset, ref
