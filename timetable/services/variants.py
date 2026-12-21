"""Запуск решателя для семестра и хранение вариантов в БД.

``run_and_save`` вызывают обработчик фоновых расчётов и ``manage.py solve_semester``
(через ``services.runs.execute``); прогресс приходит в ``progress``.
"""

from __future__ import annotations

from copy import copy
from typing import Any

from django.db import transaction

from scheduler.criteria import PRESETS, Crit, Mode, WeightProfile
from scheduler.domain import Assignment, Problem, Schedule, VisitAllowance, Week
from scheduler.serialization import from_dict, problem_from_dict, problem_to_dict, to_jsonable
from scheduler.solver import CpSatSolver, ProgressCallback, SolveParams, SolveResult
from scheduler.teacher_limits import GAP_RULES, TeacherAllowance
from scheduler.validator import Report, validate

from .. import models as m
from .gap_consent import read_gap_policy
from .problem import build_problem


def profile_from_preset(preset: m.WeightPreset | None) -> WeightProfile:
    """Пресет БД → профиль ядра. Отсутствующие веса берутся по умолчанию."""
    if preset is None:
        return PRESETS["default"]
    base = WeightProfile()
    weights = dict(base.weights)
    for k, v in (preset.weights or {}).items():
        try:
            weights[Crit(k)] = int(v)
        except ValueError:
            continue  # неизвестный критерий из старой версии — пропускаем
    pref_cost = dict(base.pref_cost)
    for k, v in (preset.pref_cost or {}).items():
        pref_cost[int(k)] = int(v)
    levels = [[Crit(c) for c in lv if c in Crit._value2member_map_] for lv in (preset.lex_levels or [])]
    return WeightProfile(
        name=preset.name,
        mode=Mode(preset.mode),
        weights=weights,
        pref_cost=pref_cost,
        lex_levels=levels or base.lex_levels,
    )


def default_preset() -> m.WeightPreset | None:
    return m.WeightPreset.objects.filter(is_default=True).first()


@transaction.atomic
def save_variant(
    sem: m.Semester,
    problem: Problem,
    schedule: Schedule,
    name: str,
    *,
    user: Any = None,
    params: dict[str, Any] | None = None,
    report: Report | None = None,
    solver_status: str = "",
    objective: float | None = None,
    wall_time_s: float | None = None,
    profile: WeightProfile | None = None,
    run: m.SolveRun | None = None,
) -> m.ScheduleVariant:
    rep = report or validate(problem, schedule, profile)
    v = m.ScheduleVariant.objects.create(
        semester=sem,
        name=name,
        created_by=user if getattr(user, "pk", None) else None,
        solver=str(schedule.meta.get("solver", "")),
        solver_status=solver_status,
        params={
            **(params or {}),
            **({"departures": rep.departures} if problem.visit_allowance or problem.teacher_allowances else {}),
        },
        problem_snapshot=problem_to_dict(problem),
        breakdown={c.value: n for c, n in rep.breakdown.items() if n},
        total=rep.total,
        objective=objective,
        wall_time_s=wall_time_s,
        run=run,
    )
    existing_items = set(m.WorkloadItem.objects.filter(semester=sem).values_list("pk", flat=True))
    existing_rooms = set(m.Room.objects.values_list("pk", flat=True))
    rows = []
    for a in schedule.assignments:
        sl = problem.grid.slot_by_id[a.slot_id]
        item_pk = int(a.item_id) if a.item_id.isdigit() and int(a.item_id) in existing_items else None
        room_pk = int(a.room_id) if a.room_id and a.room_id.isdigit() and int(a.room_id) in existing_rooms else None
        rows.append(
            m.ScheduleAssignment(
                variant=v,
                item_id=item_pk,
                item_key=a.item_id,
                week=a.week.value,
                day=sl.day,
                pair=sl.pair,
                room_id=room_pk,
                room_key=a.room_id or "",
                teacher_remote=a.teacher_remote,
                online_fallback=a.online_fallback,
            )
        )
    m.ScheduleAssignment.objects.bulk_create(rows, batch_size=1000)
    return v


def scoring_profile(variant: m.ScheduleVariant) -> WeightProfile | None:
    """Повторная проверка не зависит от правок профиля или удаления запуска."""
    data = variant.params.get("scoring_profile")
    if not data and variant.run_id:
        data = (variant.run.input_snapshot or {}).get("profile")
    return from_dict(WeightProfile, data) if data else None


def load_variant(v: m.ScheduleVariant) -> tuple[Problem, Schedule]:
    """Вариант → (задача из снимка, расписание). Не зависит от текущего состояния справочников."""
    problem = problem_from_dict(v.problem_snapshot)
    sched = Schedule(
        [
            Assignment(
                a.item_key, Week(a.week), f"{a.day}-{a.pair}", a.room_key or None, a.teacher_remote, a.online_fallback
            )
            for a in v.assignments.all()
        ],
        meta={"variant_id": v.pk},
    )
    return problem, sched


def load_for_report(v: m.ScheduleVariant) -> tuple[Problem, Schedule, set[str], Problem]:
    """Снимок расписания с актуальными согласиями для проверки и утверждения."""
    snapshot, schedule = load_variant(v)
    problem = copy(snapshot)
    problem.gap_limits, revoked = read_gap_policy(v.semester)
    problem.teacher_allowances = [a for a in problem.teacher_allowances if a.rule not in GAP_RULES]
    return problem, schedule, revoked, snapshot


def load_for_check(v: m.ScheduleVariant) -> tuple[Problem, Schedule]:
    problem, schedule, _, _ = load_for_report(v)
    return problem, schedule


class ApproveError(Exception):
    pass


@transaction.atomic
def approve_variant(v: m.ScheduleVariant) -> None:
    """Утвердить вариант: остальные варианты семестра — в черновики. Вариант с жёсткими
    нарушениями (по независимому валидатору) утвердить нельзя."""
    # Сериализуем утверждения одного семестра, даже когда пока нет утверждённого варианта.
    semester = m.Semester.objects.select_for_update().get(pk=v.semester_id)
    current = semester.variants.get(pk=v.pk)
    problem, sched = load_for_check(current)
    rep = validate(problem, sched)
    for issue in rep.hard:
        if issue.code.startswith("teacher_gap_"):
            raise ApproveError(f"Вариант нельзя утвердить: {issue.message}")
    if not rep.ok:
        raise ApproveError(f"Вариант нельзя утвердить: {len(rep.hard)} жёстких нарушений")
    m.ScheduleVariant.objects.filter(semester_id=v.semester_id, status=m.ScheduleVariant.Status.APPROVED).exclude(
        pk=v.pk
    ).update(status=m.ScheduleVariant.Status.DRAFT)
    current.status = m.ScheduleVariant.Status.APPROVED
    current.save(update_fields=["status"])
    v.status = current.status


def run_and_save(
    sem: m.Semester,
    params: SolveParams,
    *,
    name_prefix: str = "Вариант",
    user: Any = None,
    progress: ProgressCallback | None = None,
    run: m.SolveRun | None = None,
) -> tuple[SolveResult, list[m.ScheduleVariant]]:
    problem, result = solve_problem(sem, params, progress=progress, run=run)
    return result, save_result(sem, params, problem, result, name_prefix=name_prefix, user=user, run=run)


def solve_problem(
    sem: m.Semester, params: SolveParams, *, progress: ProgressCallback | None, run: m.SolveRun | None
) -> tuple[Problem, SolveResult]:
    problem = problem_from_dict(run.input_snapshot["source"]) if run and run.input_snapshot else build_problem(sem)
    if run and run.teacher_allowances:
        problem.teacher_allowances = [TeacherAllowance(**a) for a in run.teacher_allowances]
    if run and run.visit_allowance:
        problem.visit_allowance = VisitAllowance(**run.visit_allowance)
    result = CpSatSolver().solve(problem, params, progress)
    if run and not run.input_snapshot and any(f.proposal for f in result.precheck):
        from dataclasses import replace

        from .scenarios import digest

        source = replace(problem, teacher_allowances=[], visit_allowance=None)
        run.source_digest = digest(problem_to_dict(source))
    return problem, result


@transaction.atomic
def save_result(
    sem: m.Semester,
    params: SolveParams,
    problem: Problem,
    result: SolveResult,
    *,
    name_prefix: str,
    user: Any,
    run: m.SolveRun | None,
) -> list[m.ScheduleVariant]:
    saved = []
    for i, var in enumerate(result.variants, start=1):
        saved.append(
            save_variant(
                sem,
                problem,
                var.schedule,
                f"{name_prefix} {i}",
                user=user,
                params={
                    "time_limit_s": params.time_limit_s,
                    "workers": params.workers,
                    "seed": params.seed,
                    "variants": params.variants,
                    "min_diff": params.min_diff,
                    "profile": params.profile.name,
                    "scoring_profile": to_jsonable(params.profile),
                    "mode": params.profile.mode.value,
                    "reference": bool(params.reference),
                    "stopped": result.stopped,
                    # пересборка: сколько занятий сдвинуто по времени и сколько осталось в то же время, но
                    # в другой аудитории, чем в эталоне (в штраф варианта не входит)
                    **(
                        {
                            "changes": var.breakdown.get(Crit.CHANGES, 0),
                            "room_changes": var.breakdown.get(Crit.ROOM_REF, 0),
                        }
                        if params.reference
                        else {}
                    ),
                },
                solver_status=var.status.value,
                objective=var.objective,
                wall_time_s=var.wall_time_s,
                profile=params.profile,
                run=run,
            )
        )
    return saved
