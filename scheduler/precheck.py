"""Быстрые проверки задачи до запуска решателя.

Ловят очевидные противоречия за миллисекунды и формулируют их по-человечески
(«у Петрова 8 пар за цикл и 6 доступных слотов»). Ошибка (level="error")
означает, что решения точно нет; предупреждение — что-то подозрительное.
Модуль не зависит от решателя.
"""

from __future__ import annotations

import itertools
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from typing import Any

from . import teacher_limits as tl
from .constraints import CONSTRAINTS
from .domain import (
    CYCLE_WEEKS,
    DAY_NAMES,
    PREF_FORBIDDEN,
    Format,
    Problem,
    Slot,
    SyncBlock,
    Week,
    WorkloadItem,
)
from .matching import max_matching
from .pavilion import conflicts as pavilion_conflicts


@dataclass
class Finding:
    level: str  # "error" — решения точно нет; "warning" — подозрительно; "info" — подсказка диспетчеру
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    proposal: dict[str, Any] | None = None


def _limit_proposal(p: Problem, key: str, rule: str, week: int, day: int | None, actual: int) -> dict[str, Any] | None:
    """Проверяем минимальный шаг только для указанного неравенства, без изменения задачи."""
    base = tl.baseline(p, key, rule, day)
    if not base or p.visit_allowance or len(p.teacher_allowances) >= 100:
        return None
    for delta in range(1, CONSTRAINTS[rule].max_deviation + 1):
        params: dict[str, Any] = dict(rule=rule, teacher_id=key, day=day, from_week=week, deviation=delta)
        candidate = replace(p, teacher_allowances=[*p.teacher_allowances, tl.TeacherAllowance(**params)])
        if candidate.allowance_error():
            continue
        limit = tl.TeacherLimits(candidate, key).bound(rule, base, week, day)
        satisfied = actual >= limit if rule in tl.LOWER else actual <= limit
        if satisfied:
            unit = CONSTRAINTS[rule].unit
            where = f"{p.teacher_by_id[key].name}, с недели {week}" + (f", {DAY_NAMES[day]}" if day else "")
            return {
                "rule": rule,
                "participant": p.teacher_by_id[key].name,
                "from_week": week,
                "day": day,
                "minimum": delta,
                "verification": "local",
                "text": f"{where} · {unit}: с {base} до {limit}. Минимальное изменение для недели {week} — {delta}. "
                "Проверено только это условие. Для всего расписания нужен расчёт.",
                "allowance": params,
            }
    return None


def _iname(p: Problem, it: WorkloadItem) -> str:
    d = p.discipline_by_id.get(it.discipline_id)
    groups = ", ".join(sorted(p.group_by_id[g].name for g in p.item_groups(it) if g in p.group_by_id))
    return f"«{d.name if d else it.discipline_id}» ({groups or it.id})"


def _day_capacity(p: Problem, teacher: str, day: int, fmt: Format, week: Week, consecutive: int | None) -> int:
    # В каждом непрерывном отрезке пропускаем каждую (N+1)-ю доступную пару.
    count = streak = 0
    for slot in p.grid.day_slots(day):
        if not p.teacher_available(teacher, slot.id, fmt, week) or streak == consecutive:
            streak = 0
            continue
        count += 1
        streak += 1
    return count


def _pinned_limits(p: Problem, limits: tl.TeacherLimits) -> list[Finding]:
    """Первая неизбежная ошибка для каждого правила и дня."""
    key = limits.key
    pins = [pin for pin in p.pins if pin.item_id in p.item_by_id and key in p.item_by_id[pin.item_id].teacher_ids]
    if not pins:
        return []
    findings: list[Finding] = []
    for rule in (tl.MAX_DAY, tl.CONSEC, tl.MAX_DAYS):
        weekly = rule == tl.MAX_DAYS
        if rule != tl.MAX_DAY and tl.baseline(p, key, rule, None) is None:
            continue
        reported: set[int | None] = set()
        for number, active in limits.periods(rule):
            occupied: dict[int, set[str]] = defaultdict(set)
            for pin in pins:
                if pin.item_id not in active or pin.week not in (Week.BOTH, p.week_parity(number)):
                    continue
                # Для приезда periods уже исключает онлайн без брони.
                # Возможность перейти в онлайн также не гарантирует приезд.
                if weekly and p.item_by_id[pin.item_id].allow_online:
                    continue
                slot = p.grid.slot_by_id.get(pin.slot_id)
                if slot is not None:
                    occupied[slot.day].add(slot.id)
            days: list[int | None] = [None] if weekly else list(occupied)
            for day in days:
                base = tl.baseline(p, key, rule, day)
                if base is None or day in reported:
                    continue
                maximum = limits.bound(rule, base, number, day)
                where = f"{p.teacher_by_id[key].name}, неделя {number}"
                if day is None:
                    actual = len(occupied)
                    label = "дней приезда"
                else:
                    where += f", {DAY_NAMES[day]}"
                    actual = len(occupied[day])
                    label = "пар"
                    if rule == tl.CONSEC:
                        label = "пар подряд"
                        actual = streak = 0
                        for period in p.grid.day_slots(day):
                            streak = streak + 1 if period.id in occupied[day] else 0
                            actual = max(actual, streak)
                if actual > maximum:
                    message = f"{where}: {label} по закреплениям — {actual}, максимум — {maximum}"
                    findings.append(
                        Finding(
                            "error",
                            rule,
                            message,
                            {
                                "participant": p.teacher_by_id[key].name,
                                "week": number,
                                "day": day,
                                "required": actual,
                                "available": maximum,
                                "deficit": actual - maximum,
                            },
                            _limit_proposal(p, key, rule, number, day, actual),
                        )
                    )
                    reported.add(day)
    return findings


def precheck(p: Problem) -> list[Finding]:
    out: list[Finding] = []

    def err(code: str, msg: str) -> None:
        out.append(Finding("error", code, msg))

    def warn(code: str, msg: str) -> None:
        out.append(Finding("warning", code, msg))

    if error := p.allowance_error():
        err("visit_allowance", error)

    # ---------------------------------------------------- ссылочная целостность
    ids = [it.id for it in p.items]
    if len(set(ids)) != len(ids):
        err("dup_item", "Повторяющиеся идентификаторы элементов нагрузки")
    room_types = {t.id for t in p.room_types}
    broken: set[str] = set()
    for it in p.items:
        problems = []
        if it.discipline_id not in p.discipline_by_id:
            problems.append(f"дисциплина {it.discipline_id}")
        problems += [f"преподаватель {t}" for t in it.teacher_ids if t not in p.teacher_by_id]
        problems += [f"группа {g}" for g in it.group_ids if g not in p.group_by_id]
        problems += [f"подгруппа {s}" for s in it.subgroup_ids if s not in p.subgroup_by_id]
        if problems:
            err("bad_ref", f"Элемент {it.id}: неизвестные ссылки — {', '.join(problems)}")
            broken.add(it.id)
        if not it.teacher_ids:
            err("no_teacher", f"Элемент {it.id}: не указан преподаватель")
            broken.add(it.id)
        if it.pairs_per_cycle <= 0:
            err("bad_count", f"Элемент {it.id}: число пар за цикл должно быть > 0")
            broken.add(it.id)
        if it.format is Format.IN_PERSON and it.room_type_id not in room_types:
            err("no_room_type", f"Элемент {it.id}: очному занятию нужен тип аудитории из справочника")
            broken.add(it.id)
        elif it.room_type_id is not None and it.room_type_id not in room_types:
            err("no_room_type", f"Элемент {it.id}: неизвестный тип аудитории {it.room_type_id}")
            broken.add(it.id)
        if not it.group_ids and not it.subgroup_ids and it.id not in p.block_of_item:
            err("no_participants", f"Элемент {it.id}: нет участников (групп или подгрупп)")
            broken.add(it.id)
    for b in p.blocks:
        for g in b.group_ids:
            if g not in p.group_by_id:
                err("bad_ref", f"Блок «{b.name}»: неизвестная группа {g}")
        for iid in b.item_ids:
            if iid not in p.item_by_id:
                err("bad_ref", f"Блок «{b.name}»: неизвестный элемент {iid}")
                broken.add(iid)
    for m in p.merges:
        for iid in m.item_ids:
            if iid not in p.item_by_id:
                err("bad_ref", f"Объединение {m.id}: неизвестный элемент {iid}")
    if out:
        return out  # дальше без целостных ссылок проверять бессмысленно

    items = p.items
    slots = p.slots
    allowed = {it.id: p.allowed_slots(it) for it in items}
    for code, message, sid, week, _ in pavilion_conflicts(p, p.pins):
        err(code, f"{message} (закрепление {sid}, {week.value})")

    # ---------------------------------------------------- элементы
    for it in items:
        name = _iname(p, it)
        if it.pavilion and (it.format is Format.ONLINE or it.allow_online):
            err("pavilion_format", f"{name}: для павильона нужен очный формат без перехода в онлайн")
        if it.pavilion and not allowed[it.id]:
            err("pavilion_weekday", f"{name}: для павильона нет доступной пары в среду")
        need_slots = it.weekly_count + it.blink_count
        if len(allowed[it.id]) < need_slots:
            err(
                "item_slots",
                f"{name}: нужно {need_slots} разных слотов, с учётом ограничений доступно {len(allowed[it.id])}",
            )
        elif it.weekly_count and sum(p.teachers_allow(it, s.id, Week.BOTH) for s in allowed[it.id]) < it.weekly_count:
            err("weekly_slots", f"{name}: нет {it.weekly_count} общих слотов чётной и нечётной недель")
        if it.is_alt_week:
            if it.pairs_per_cycle % 2:
                err(
                    "alt_odd",
                    f"{name}: схема «через неделю» ставит пары по две подряд — нужно чётное число "
                    f"пар за цикл, указано {it.pairs_per_cycle}",
                )
            elif not any(
                _has_adjacent_pair(p, [s for s in allowed[it.id] if p.teachers_allow(it, s.id, k)]) for k in CYCLE_WEEKS
            ):
                err("alt_no_pair", f"{name}: схема «через неделю» — нет ни одной пары соседних слотов без «не могу»")
        elif it.double and (it.weekly_count < 2 or it.weekly_count % 2):
            err("double", f"{name}: сдвоенная пара требует чётного числа еженедельных вхождений (≥ 2)")
        if it.teacher_in_room and it.format is Format.IN_PERSON:
            warn("in_room_in_person", f"{name}: «бронь аудитории преподавателю» имеет смысл только для онлайн-занятий")
        if it.allow_online and it.format is not Format.IN_PERSON:
            err("fallback_format", f"{name}: разрешение на онлайн применимо только к очным занятиям")
        if it.required_room_id and (it.allow_online or not it.needs_room):
            err(
                "required_room",
                f"{name}: обязательная аудитория несовместима с переходом в онлайн или отсутствием брони",
            )
        if it.pc_policy not in ("any", "prefer_without", "forbid") or (it.pc_policy != "any" and not it.needs_room):
            err("pc_policy", f"{name}: некорректное правило ПК")
        if it.needs_room and not it.allow_online and not p.eligible_rooms([it]):
            code, msg = _why_no_room(p, it)
            err(code, f"{name}: {msg}")
        for t in it.teacher_ids:
            tc = sum(1 for x in it.teacher_ids if x == t)
            if tc > 1:
                err("dup_teacher", f"{name}: преподаватель указан дважды")

    # ---------------------------------------------------- синхронные блоки
    for b in p.blocks:
        b_items = [p.item_by_id[i] for i in b.item_ids]
        if not b_items:
            err("block_empty", f"Блок «{b.name}» пуст")
            continue
        patterns = {(it.week_pattern, it.double) for it in b_items}
        if len({it.pavilion for it in b_items}) > 1:
            err("pavilion_block", f"Блок «{b.name}»: отметка павильона должна совпадать у всех участников")
        if len(patterns) > 1:
            err(
                "block_pattern",
                f"Блок «{b.name}»: у занятий разная схема недель или сдвоенность — "
                f"в синхронном блоке она должна совпадать",
            )
        _block_rooms(p, b, b_items, err, warn)
        counts = {it.pairs_per_cycle for it in b_items}
        if len(counts) > 1:
            err(
                "block_counts",
                f"Блок «{b.name}»: у занятий разное число пар за цикл {sorted(counts)} — "
                f"сейчас все подгруппы блока обязаны идти синхронно",
            )
        teachers = [t for it in b_items for t in it.teacher_ids]
        dup = {t for t in teachers if teachers.count(t) > 1}
        for t in sorted(dup):
            err("block_teacher", f"Блок «{b.name}»: {p.teacher_by_id[t].name} ведёт две подгруппы одновременно")
        common = allowed[b_items[0].id]
        if not common:
            err("block_no_slot", f"Блок «{b.name}»: нет ни одного слота, где свободны все его группы и преподаватели")
        if any(it.id in p.merge_of_item for it in b_items):
            err("block_merge", f"Блок «{b.name}»: элементы блока не могут входить в допустимое объединение")

    # ---------------------------------------------------- нагрузка преподавателей до объединений
    load_t: dict[str, int] = defaultdict(int)
    onsite_load: dict[str, int] = defaultdict(int)
    for it in items:
        for t in it.teacher_ids:
            load_t[t] += it.pairs_per_cycle
            if it.format is Format.IN_PERSON and not it.allow_online:
                onsite_load[t] += it.pairs_per_cycle

    # ---------------------------------------------------- объединения
    joinable: dict[str, list[tuple[str, str]]] = {}
    room_pairs: dict[str, list[tuple[str, str]]] = {}
    for m in p.merges:
        ms = [p.item_by_id[i] for i in m.item_ids]
        if len(ms) < 2:
            err("merge_small", f"Объединение {m.id}: нужно минимум два элемента")
            continue
        if len({it.merge_key() for it in ms}) > 1:
            err(
                "merge_mismatch",
                f"Объединение {m.id}: у элементов должны совпадать дисциплина, преподаватель, "
                f"число пар, формат, тип аудитории, павильон и схема недель",
            )
            continue
        pairs = list(p.merge_pairs(m))
        if not pairs:
            continue
        # Доступность времени проверяем независимо от ресурсов аудиторий.
        joinable[m.id] = [(a.id, b.id) for a, b in pairs]
        # У всех кандидатов одни преподаватели и число пар. Выиграть можно одну строку.
        member = ms[0]
        onsite_pair = any(not a.allow_online and not b.allow_online for a, b in pairs)
        for t in member.teacher_ids:
            load_t[t] -= member.pairs_per_cycle
            if member.format is Format.IN_PERSON and onsite_pair:
                onsite_load[t] -= member.pairs_per_cycle
        if not member.needs_room:
            continue
        room_pairs[m.id] = [(a.id, b.id) for a, b in pairs if p.eligible_rooms([a, b])]
        if not room_pairs[m.id] and not any(a.allow_online and b.allow_online for a, b in pairs):
            warn(
                "merge_room",
                f"Объединение {m.id}: ни для одной пары групп нет подходящей аудитории "
                f"({'вместимость, ' if p.policy.check_capacity else ''}тип, оборудование) — объединение невозможно",
            )
    seen_m: dict[str, str] = {}
    for m in p.merges:
        for i in m.item_ids:
            if i in seen_m:
                err("merge_overlap", f"Элемент {i} входит в два объединения ({seen_m[i]}, {m.id})")
            seen_m[i] = m.id

    # ---------------------------------------------------- преподаватели
    for t in p.teachers:
        load = load_t.get(t.id, 0)
        if not load:
            continue
        consecutive, required_run = p.teacher_consecutive_limit(t.id)
        bound = consecutive if required_run else None
        scoped = tl.TeacherLimits(p, t.id)

        out.extend(_pinned_limits(p, scoped))

        free: dict[Week, dict[int, int]] = {}
        onsite: dict[Week, dict[int, int]] = {}
        for k in CYCLE_WEEKS:
            free[k], onsite[k] = {}, {}
            for d in p.grid.days:
                run = scoped.bound(tl.CONSEC, bound, scoped.first(k), d) if bound is not None else None
                free[k][d] = _day_capacity(p, t.id, d, Format.ONLINE, k, run)
                onsite[k][d] = _day_capacity(p, t.id, d, Format.IN_PERSON, k, run)
        avail = sum(p.teacher_available(t.id, s.id, Format.ONLINE, k) for s in slots for k in CYCLE_WEEKS)
        for day in p.grid.days:
            limit, hard = p.teacher_limit(t.id, day)
            if hard and limit is not None:
                for k in CYCLE_WEEKS:
                    daily = scoped.bound(tl.MAX_DAY, limit, scoped.first(k), day)
                    free[k][day] = min(free[k][day], daily)
                    onsite[k][day] = min(onsite[k][day], daily)
        odd_cap, even_cap = (sum(free[k].values()) for k in CYCLE_WEEKS)
        cap = odd_cap + even_cap
        if load > cap:
            extra = " с учётом дневных лимитов" if cap < avail else ""
            if bound is not None and cap < avail:
                extra += f", максимум {bound} пар подряд"
            split = f"по {odd_cap} в неделю" if odd_cap == even_cap else f"нечётная {odd_cap}, чётная {even_cap}"
            err(
                "teacher_capacity",
                f"У {t.name} {load} пар за двухнедельный цикл, а доступных слотов {cap} ({split}{extra})",
            )
        onsite_cap = sum(sum(days.values()) for days in onsite.values())
        low, high = t.min_visit_days, t.max_visit_days
        if low is not None and high is not None and low > high:
            err("visit_range", f"У {t.name} минимум дней приезда {low} больше максимума {high}")
        if high is not None and t.max_visit_days_hard:
            visit_cap = sum(
                sum(sorted(days.values(), reverse=True)[: scoped.bound(tl.MAX_DAYS, high, scoped.first(k))])
                for k, days in onsite.items()
            )
            if onsite_load[t.id] > visit_cap:
                err(
                    "teacher_max_visits",
                    f"У {t.name} за цикл {onsite_load[t.id]} очных пар, за {high} дн. в неделю "
                    f"можно разместить не более {visit_cap} за цикл",
                )
        if low is not None and t.min_visit_days_hard:
            for number, active in scoped.periods(tl.MIN_DAYS):
                lessons = [p.item_by_id[i] for i in active]
                if not any(it.weekly_count for it in lessons):
                    continue
                available_days = sum(v > 0 for v in free[p.week_parity(number)].values())
                upper = min(available_days, sum(it.weekly_count + it.blink_count for it in lessons))
                needed = scoped.bound(tl.MIN_DAYS, low, number)
                if upper < needed:
                    err(
                        "teacher_min_visits",
                        f"У {t.name} на неделе {number} возможно до {upper} дней приезда при минимуме {needed}",
                    )
                    break
        minimum, min_hard = p.teacher_minimum(t.id)
        if min_hard and minimum and minimum > 1 and onsite_load[t.id]:
            # Дистанционная пара с бронью аудитории тоже считается приездом.
            has_booking = any(it.teacher_in_room and t.id in it.teacher_ids for it in p.items)
            possible = free if has_booking else onsite
            best_day = max((v for days in possible.values() for v in days.values()), default=0)
            if best_day < minimum and not scoped.scoped(tl.MIN_DAY):
                err(
                    "teacher_min_day",
                    f"У {t.name} обязательный минимум {minimum} пар на площадке, доступно не более {best_day} в день",
                )
        if minimum and min_hard and scoped.scoped(tl.MIN_DAY):
            for number, active in scoped.periods(tl.MIN_DAY):
                lessons = [p.item_by_id[i] for i in active]
                if not any(it.weekly_count and not it.allow_online for it in lessons):
                    continue
                total = sum(it.weekly_count + it.blink_count for it in lessons)
                if not any(
                    min(total, n) >= scoped.bound(tl.MIN_DAY, minimum, number, d)
                    for d, n in free[p.week_parity(number)].items()
                ):
                    err("teacher_min_day", f"{t.name}, неделя {number}: недостаточно пар для обязательного приезда")
                    break
        if onsite_cap < cap and onsite_load[t.id] > onsite_cap:
            err(
                "teacher_onsite_capacity",
                f"У {t.name} очных пар за цикл: {onsite_load[t.id]}, доступно: {onsite_cap}",
            )
        elif load <= cap and load > avail - 2 and avail:
            warn(
                "teacher_tight",
                f"У {t.name} почти не осталось свободы: {load} пар за цикл на {avail} доступных слотов",
            )

    # После окончания короткого курса еженедельный приезд может остаться без второй пары.
    # Мигающие и переводимые в онлайн пары учитываем только в верхней оценке.
    for kind, key, baseline, member_ids in p.period_minima():
        if kind != "teacher" or not p.teacher_minimum(key)[1]:
            continue
        members = [p.item_by_id[i] for i in member_ids]
        for week in p.later_week_samples(member_ids):
            required = p.period_minimum(kind, key, week, baseline)
            active_items = [it for it in members if p.active_in_week(it, week)]
            if not any(it.weekly_count and not it.allow_online for it in active_items):
                continue
            possible_pairs = sum(it.weekly_count + it.blink_count for it in active_items)
            if possible_pairs < required:
                out.append(
                    Finding(
                        "error",
                        tl.MIN_DAY,
                        f"{p.teacher_by_id[key].name}, неделя {week}: обязателен приезд, "
                        f"доступно пар на площадке — {possible_pairs}, обязательный минимум — {required}",
                        {
                            "participant": p.teacher_by_id[key].name,
                            "week": week,
                            "required": required,
                            "available": possible_pairs,
                            "deficit": required - possible_pairs,
                        },
                        _limit_proposal(p, key, tl.MIN_DAY, week, None, possible_pairs),
                    )
                )
                break

    # ---------------------------------------------------- группы (по «клеткам» студентов)
    for g in p.groups:
        lim = p.course_by_num[g.course].limits if g.course in p.course_by_num else None
        free_by_day: dict[int, int] = defaultdict(int)
        for s in slots:
            if p.group_pref(g.id, s.id) > PREF_FORBIDDEN:
                free_by_day[s.day] += 1
        cap = sum(
            min(v, lim.max_per_day) if (lim and lim.max_per_day_hard and lim.max_per_day is not None) else v
            for v in free_by_day.values()
        )
        for cell in p.group_cells(g.id):
            load = 0
            seen_blocks: set[str] = set()
            for it in items:
                whole, subs = p.occupancy(it)
                if g.id in whole or any(s in cell for s in subs):
                    blk = p.block_of_item.get(it.id)
                    if blk:
                        if blk.id in seen_blocks:
                            continue
                        seen_blocks.add(blk.id)
                    load += it.pairs_per_cycle
            if load > 2 * cap:
                who = g.name + (f" ({', '.join(p.subgroup_by_id[s].name for s in cell)})" if cell else "")
                err(
                    "group_capacity",
                    f"У группы {who} {load} пар за цикл, а доступно {2 * cap} слотов (по {cap} в неделю)",
                )

    if not has_errors(out) or any(f.code in {"teacher_capacity", "group_capacity"} for f in out):
        out.extend(_joint_capacity(p, allowed, joinable))

    # ---------------------------------------------------- аудитории в целом
    # для каждого «набора подходящих аудиторий» S: занятий, которым годятся только аудитории из S,
    # за цикл не больше, чем |S| аудиторий × слоты × 2 недели (минус занятые не нами слоты)
    sets: dict[frozenset[str], int] = defaultdict(int)
    room_sets: dict[str, frozenset[str]] = {}
    for it in items:
        if it.needs_room and not it.allow_online:
            rs = frozenset(r.id for r in p.eligible_rooms([it]))
            if rs:
                room_sets[it.id] = rs
                sets[rs] += it.pairs_per_cycle
    for S in sets:
        demand = sum(d for rs, d in sets.items() if rs <= S)
        # Вычитаем один кабинет только если обе строки пары уже учтены в спросе на S.
        for pairs in room_pairs.values():
            for a, b in pairs:
                if a in room_sets and b in room_sets and room_sets[a] <= S and room_sets[b] <= S:
                    demand -= p.item_by_id[a].pairs_per_cycle
                    break
        supply = sum(2 * sum(1 for sl in slots if p.room_free(p.room_by_id[r], sl.id, late_ok=True)) for r in S)
        if demand > supply:
            names = ", ".join(sorted(p.room_by_id[r].name for r in S)[:6]) + ("…" if len(S) > 6 else "")
            err(
                "rooms_total",
                f"Аудиторий не хватает в принципе: занятиям, которым подходят только {names}, нужно {demand} "
                f"пар-аудиторий за цикл, а есть {supply}",
            )

    _candidates(p, out)

    # ---------------------------------------------------- закрепления
    seen_pin: set[tuple[str, Week, str]] = set()
    for pin in p.pins:
        it = p.item_by_id.get(pin.item_id)
        if it is None:
            err("pin_ref", f"Закрепление ссылается на неизвестный элемент {pin.item_id}")
            continue
        name = _iname(p, it)
        slot = p.grid.slot_by_id.get(pin.slot_id)
        if slot is None:
            err("pin_slot", f"Закрепление {name}: слота {pin.slot_id} нет в сетке")
            continue
        where = f"{DAY_NAMES[slot.day]} {slot.pair} пара"
        if pin.week is Week.BOTH and it.weekly_count == 0:
            err("pin_week", f"Закрепление {name}: у элемента нет еженедельных пар")
        if pin.week is not Week.BOTH and it.blink_count == 0:
            err("pin_week", f"Закрепление {name}: у элемента нет мигающей пары")
        rs = p.eligible_rooms([it]) if it.needs_room and not it.allow_online else []
        if rs and all(p.room_closed(r, slot.id, it.may_end_early) for r in rs):
            err(
                "pin_closed",
                f"Закрепление {name} → {where}: площадка к концу этой пары закрыта"
                + ("" if it.may_end_early else " — если занятие можно закончить раньше, отметьте это у него"),
            )
        elif slot not in allowed[it.id] or not p.teachers_allow(it, slot.id, pin.week):
            err("pin_forbidden", f"Закрепление {name} → {where}: слот недоступен для этого занятия")
        key = (pin.item_id, pin.week, pin.slot_id)
        if key in seen_pin:
            err("pin_dup", f"Закрепление {name} → {where} указано дважды")
        seen_pin.add(key)
        if pin.room_id and pin.room_id not in p.room_by_id:
            err("pin_room", f"Закрепление {name}: неизвестная аудитория {pin.room_id}")
        if (
            pin.room_id
            and pin.room_id in p.room_by_id
            and (it.required_room_id or it.pc_policy == "forbid")
            and not any(r.id == pin.room_id for r in p.eligible_rooms([it]))
        ):
            err("pin_room", f"Закрепление {name}: аудитория не отвечает требованиям занятия")
        if pin.item_id in p.block_of_item:
            warn("pin_block", f"Закрепление {name} действует на весь синхронный блок")
    by_item: dict[str, dict[Week, int]] = defaultdict(lambda: defaultdict(int))
    for pin in p.pins:
        by_item[pin.item_id][pin.week] += 1
    for iid, ws in by_item.items():
        it = p.item_by_id.get(iid)
        if it is None:
            continue
        if ws[Week.BOTH] > it.weekly_count or ws[Week.ODD] + ws[Week.EVEN] > it.blink_count:
            err("pin_count", f"Закреплений {_iname(p, it)} больше, чем пар в нагрузке")
    return out


def _joint_capacity(
    p: Problem, allowed: dict[str, list[Slot]], joinable: dict[str, list[tuple[str, str]]]
) -> list[Finding]:
    """Необходимое условие в первые две недели, когда пересекаются короткие курсы."""
    demands: dict[str, list[list[str]]] = {}
    for it in p.items:
        weeks = []
        rows = []
        for number in (1, 2):
            if not p.active_in_week(it, number):
                continue
            parity = p.week_parity(number)
            options = [f"{number}/{slot.id}" for slot in allowed[it.id] if p.teachers_allow(it, slot.id, parity)]
            weeks.append(options)
            rows.extend([options] * it.weekly_count)
        if len(weeks) == 2:
            rows.extend([weeks[0] + weeks[1]] * it.blink_count)
        demands[it.id] = rows

    findings: list[Finding] = []

    def required_slots(rows: list[WorkloadItem]) -> int:
        # В каждом наборе одна пара может делить слот. Считаем только вхождения
        # внутри проверяемого множества, в том числе для свидетельства Холла.
        counts = Counter(it.id for it in rows)
        saved = sum(max(min(counts[a], counts[b]) for a, b in pairs) for pairs in joinable.values())
        return len(rows) - saved

    def check(who: str, items: list[WorkloadItem]) -> None:
        options: list[list[str]] = []
        owners: list[WorkloadItem] = []
        seen: set[str] = set()
        for it in items:
            block = p.block_of_item.get(it.id)
            if block:
                if block.id in seen:
                    continue
                seen.add(block.id)
            options.extend(demands[it.id])
            owners.extend([it] * len(demands[it.id]))
        match = max_matching(options, all_deficits=True)
        if not match.perfect:
            # Свидетельство Холла может быть меньше всей нагрузки участника.
            conflict = [owners[i] for i in match.deficient]
            need, available = required_slots(conflict), len(match.neighbourhood)
            deficit = need - available
            if deficit <= 0:
                return
            required = required_slots(owners)
            capacity = required - deficit
            subset = {it.id: it for it in conflict}
            blocks = {b.id: b.name for it in subset.values() if (b := p.block_of_item.get(it.id))}
            names = list(blocks.values()) + [_iname(p, it) for it in subset.values() if it.id not in p.block_of_item]
            message = (
                f"{who}, недели 1–2: требуется {required} пар, можно разместить максимум {capacity}. "
                f"Дефицит слотов — {deficit}. В конфликте: {', '.join(names)}. "
                f"Для этих занятий требуется {need} слотов, доступно {available}."
            )
            findings.append(
                Finding(
                    "error",
                    "joint_slot_capacity",
                    message,
                    {
                        "participant": who,
                        "weeks": [1, 2],
                        "required": required,
                        "available": capacity,
                        "deficit": deficit,
                        "witness": {
                            "blocks": blocks,
                            "items": list(subset),
                            "required": need,
                            "available": available,
                            "slots": sorted(match.neighbourhood),
                        },
                    },
                    {
                        "rule": "joint_slot_capacity",
                        "participant": who,
                        "weeks": [1, 2],
                        "verification": "hypothesis",
                        "text": f"Совместная доступность · {who}, недели 1–2. "
                        f"Нужно освободить как минимум {deficit} дополнительных слотов или пересмотреть нагрузку. "
                        "Запреты и закрепления сохраняются.",
                    },
                )
            )

    for t in p.teachers:
        check(t.name, [it for it in p.items if t.id in it.teacher_ids])
    for g in p.groups:
        for cell in p.group_cells(g.id):
            group_items = []
            for it in p.items:
                whole, subs = p.occupancy(it)
                if g.id in whole or any(s in cell for s in subs):
                    group_items.append(it)
            label = ", ".join(p.subgroup_by_id[s].name for s in cell)
            check(f"Группа {g.name}" + (f" ({label})" if label else ""), group_items)
    return findings


def has_errors(findings: list[Finding]) -> bool:
    return any(f.level == "error" for f in findings)


def _has_adjacent_pair(p: Problem, allowed: list[Slot]) -> bool:
    ok = {s.id for s in allowed}
    for d in p.grid.days:
        ds = p.grid.day_slots(d)
        if any(a.id in ok and b.id in ok for a, b in itertools.pairwise(ds)):
            return True
    return False


def _block_rooms(p: Problem, b: SyncBlock, b_items: list[WorkloadItem], err: Any, warn: Any) -> None:
    """Все подгруппы блока идут одновременно — хватит ли аудиторий в один момент?"""
    needing = [it for it in b_items if it.needs_room and not it.allow_online]
    if needing:
        res = max_matching([[r.id for r in p.eligible_rooms([it])] for it in needing])
        if not res.perfect:
            short = [needing[i] for i in res.deficient]
            err(
                "block_rooms",
                f"Блок «{b.name}»: одновременно нужно {len(needing)} аудиторий; подгруппам "
                f"{', '.join(it.label or it.id for it in short)} подходят только "
                f"{len(res.neighbourhood)} аудитории — не хватает по "
                f"{'вместимости, ' if p.policy.check_capacity else ''}типу или оборудованию",
            )
    sizes = [it.headcount for it in b_items]
    if p.policy.check_capacity and sizes and all(x is not None for x in sizes):
        students = sum(p.group_by_id[g].size for g in b.group_ids if g in p.group_by_id)
        placed = sum(x for x in sizes if x is not None)
        if placed < students:
            warn(
                "block_headcount",
                f"Блок «{b.name}»: в подгруппах {placed} мест, а в группах блока {students} "
                f"студентов — не все распределены по уровням",
            )


def _candidates(p: Problem, out: list[Finding]) -> None:
    """Подсказки диспетчеру (не ошибки): к каким элементам, вероятно, применимы особые схемы."""
    for its in p.stream_candidates():
        disc = p.discipline_by_id[its[0].discipline_id].name
        groups = " + ".join(sorted(p.group_by_id[it.group_ids[0]].name for it in its))
        teachers = ", ".join(p.teacher_by_id[t].name for t in its[0].teacher_ids)
        out.append(
            Finding(
                "info",
                "stream_candidate",
                f"«{disc}» ({teachers}): {groups} — одна дисциплина курса, те же часы и преподаватель — "
                f"можно разрешить выбор двух групп для совместного занятия",
            )
        )
    by_teacher: dict[str, list[WorkloadItem]] = defaultdict(list)
    for it in p.items:
        for t in it.teacher_ids:
            by_teacher[t].append(it)
    for t, its in by_teacher.items():
        # кафедра кино: единственная дисциплина преподавателя, 1 пара в неделю → «через неделю»
        if (
            len({it.discipline_id for it in its}) == 1
            and all(it.pairs_per_cycle == 2 and not it.is_alt_week for it in its)
            and not any(it.id in p.block_of_item for it in its)
        ):
            disc = p.discipline_by_id[its[0].discipline_id].name
            out.append(
                Finding(
                    "info",
                    "alt_candidate",
                    f"{p.teacher_by_id[t].name}: единственная дисциплина «{disc}», 1 пара в неделю — "
                    f"кандидат на схему «через неделю» (2 пары подряд раз в две недели)",
                )
            )
        # дистант у преподавателя, который в этом семестре ведёт и очные занятия → нужна бронь
        if any(it.format is Format.IN_PERSON for it in its):
            for it in its:
                if it.format is Format.ONLINE and not it.teacher_in_room:
                    out.append(
                        Finding(
                            "info",
                            "room_booking_candidate",
                            f"{_iname(p, it)}: онлайн, а {p.teacher_by_id[t].name} ведёт и очные "
                            f"занятия — возможно, нужна бронь аудитории преподавателю",
                        )
                    )


def _why_no_room(p: Problem, it: WorkloadItem) -> tuple[str, str]:
    """Человекочитаемая причина, почему занятию не подходит ни одна аудитория."""
    rooms = p.active_rooms
    if it.required_room_id:
        rooms = [r for r in rooms if r.id == it.required_room_id]
        if not rooms:
            return "required_room", f"обязательная аудитория №{it.required_room_id} отсутствует или неактивна"
    if it.pc_policy == "forbid":
        rooms = [r for r in rooms if not r.has_pc]
        if not rooms:
            return "pc_forbidden", "нет допустимых аудиторий без ПК"
    if it.room_type_id:
        rooms = [r for r in rooms if it.accepts_type(r.type_id)]
        tname = next((t.name for t in p.room_types if t.id == it.room_type_id), it.room_type_id)
        if not rooms:
            return "no_rooms", f"нет ни одной активной аудитории типа «{tname}»"
    need = p.room_need([it])
    big = [r for r in rooms if p.fits(r, need)]
    if not big:
        return (
            "room_too_small",
            f"нужно {need} мест, а самая большая подходящая аудитория — {max(r.capacity for r in rooms)}",
        )
    req = p.required_equipment([it])
    best = max(big, key=lambda r: len(req & set(r.equipment)))
    missing = sorted(req - set(best.equipment))
    return "room_equipment", (
        f"нет аудитории со всем нужным оборудованием ({', '.join(sorted(req))}); "
        f"ближе всего {best.name}, но в ней нет: {', '.join(missing)}"
    )
