"""Решатель на Google OR-Tools CP-SAT (этап 1 — слоты, этап 2 — аудитории).

Модель
------
«Единица» (unit) — то, что получает слот целиком:
  * отдельный элемент нагрузки;
  * синхронный блок (все его элементы в одних и тех же слотах);
  * объединённое занятие допустимого объединения (альтернатива раздельным элементам).

Переменные единицы u:
  * ``w[u, s]``      — еженедельное вхождение в слоте s (обе недели), Σ = n // 2;
  * ``b[u, s, k]``   — мигающее вхождение в неделю k, Σ = n % 2.
Занятость ``o[u, s, k] = w[u, s] + b[u, s, k]``. Переменные не создаются для слотов
с «не могу» (-2) у преподавателей и групп.

Жёсткие ограничения: число вхождений; преподаватель ≤ 1 занятия в (слот, неделя);
«клетка» студентов группы ≤ 1 (подгруппы разных делений пересекаются);
агрегированные аудитории — для каждого типа и порога вместимости c: занятий
размера ≥ c не больше, чем аудиторий вместимостью ≥ c; закрепления; жёсткие
лимиты в день; сдвоенные пары.

Мягкие критерии — индикаторные переменные (см. criteria.Crit); целевая функция —
взвешенная сумма или лексикографическая цепочка. Итоговая разбивка штрафа для
диспетчера считается НЕЗАВИСИМЫМ валидатором по готовому расписанию.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from ortools.sat.python import cp_model

from .. import teacher_limits as tl
from ..criteria import Crit, WeightProfile
from ..domain import (
    CYCLE_WEEKS,
    DAY_NAMES,
    PAVILION_DAY,
    Assignment,
    Format,
    Problem,
    Schedule,
    Slot,
    SyncBlock,
    Week,
    WorkloadItem,
)
from ..precheck import has_errors, precheck
from ..validator import validate
from .base import Progress, ProgressCallback, SolveParams, SolveResult, Status, Variant
from .rooms import RoomAssignmentError, assign_rooms

#: Сколько раз этап 2 может вернуть отсечение этапу 1 для одного варианта.
MAX_ROOM_ROUNDS = 8


def _stopped(params: SolveParams) -> bool:
    return params.stop is not None and params.stop()


def _solve(
    solver: cp_model.CpSolver,
    model: cp_model.CpModel,
    stop: Callable[[], bool] | None,
    cb: cp_model.CpSolverSolutionCallback | None = None,
) -> Any:
    """``solver.solve`` с остановкой по запросу: отдельный поток раз в 0,5 с опрашивает ``stop``
    и вызывает ``stop_search`` (CP-SAT возвращает лучшее найденное к этому моменту)."""
    if stop is None:
        return solver.solve(model, cb)
    if stop():
        return cp_model.UNKNOWN
    done = threading.Event()

    def watch() -> None:
        while not done.wait(0.5):
            if stop():
                solver.stop_search()  # повторяем, пока solve не вернётся: вызов до старта поиска теряется

    t = threading.Thread(target=watch, name="cpsat-stop", daemon=True)
    t.start()
    try:
        return solver.solve(model, cb)
    finally:
        done.set()
        t.join()


# Аннотации OR-Tools для линейных выражений перегружены numpy-типами и дают mypy
# сотни ложных срабатываний; внутри модели выражения типизируем как Any.
Lit = Any
Expr = Any


@dataclass
class Unit:
    id: str
    items: list[WorkloadItem]
    n: int  # пар за цикл
    teachers: list[str]  # с повторами, если блок (повтор ловит precheck)
    whole: set[str]  # группы целиком
    subs: set[str]  # подгруппы
    online: bool
    #: Потребности в аудиториях: множество подходящих аудиторий — по одному на занятие,
    #: которому нужна аудитория (тип, вместимость, оборудование уже учтены).
    rooms: list[frozenset[str]]
    disciplines: set[str]
    heavy: bool
    double: bool
    allowed: list[Slot]
    is_merged: bool = False
    block: SyncBlock | None = None
    active: Expr = 1  # единица размещается целиком либо уступает место альтернативе
    alt: bool = False  # «через неделю»: все пары в одну неделю цикла, парами подряд
    onsite: bool = True  # преподаватель на площадке (очно или дистант из аудитории)
    #: Есть ли онлайн-часть: у смешанного блока (одна подгруппа онлайн, остальные очно) группа
    #: в этот слот и очно, и онлайн — так считает валидатор, так должна считать и модель.
    any_online: bool = False
    #: Параллельно ``rooms``: занятию можно закончить раньше, к закрытию площадки.
    rooms_late: list[bool] = field(default_factory=list)
    w: dict[str, Lit] = field(default_factory=dict)
    b: dict[tuple[str, Week], Lit] = field(default_factory=dict)
    o: dict[tuple[str, Week], Expr] = field(default_factory=dict)
    fallback: dict[tuple[str, str, Week], Lit] = field(default_factory=dict)

    def occurrence(self, sid: str, week: Week) -> Lit | None:
        return self.w.get(sid) if week is Week.BOTH else self.b.get((sid, week))

    def attending(self, it: WorkloadItem, sid: str, k: Week) -> Expr:
        return self.o[sid, k] - self.fallback.get((it.id, sid, k), 0)

    def formats(self, sid: str, k: Week, online: bool) -> list[Expr]:
        if (sid, k) not in self.o:
            return []
        if not self.fallback:
            return [self.o[sid, k]] if (self.any_online if online else not self.online) else []
        terms = []
        for it in self.items:
            if it.format is Format.ONLINE:
                if online:
                    terms.append(self.o[sid, k])
            elif not online:
                terms.append(self.attending(it, sid, k))
            elif (it.id, sid, k) in self.fallback:
                terms.append(self.fallback[it.id, sid, k])
        return terms


class CpSatSolver:
    name = "cp-sat"

    def solve(self, problem: Problem, params: SolveParams, progress: ProgressCallback | None = None) -> SolveResult:
        findings = precheck(problem)
        if has_errors(findings):
            return SolveResult(
                Status.PRECHECK_FAILED,
                precheck=findings,
                diagnostics=[f.message for f in findings if f.level == "error"],
            )
        result = SolveResult(Status.UNKNOWN, precheck=findings)
        previous: list[list[tuple[str, str, Week]]] = []
        # отсечения этапа 2 верны для задачи целиком — переходят и в следующие варианты
        cuts: list[frozenset[str]] = []
        nogoods: list[tuple[str, list[tuple[str, Week]]]] = []

        def make_builder() -> _Builder:
            # модель строится заново: уровни лексикографии одного прогона не протекают в следующий
            b = _Builder(problem, params.profile, params.reference)
            b.build()
            for keys in previous:
                b.forbid_close_to(keys, params.min_diff)
            for c in cuts:
                b.add_room_cut(c)
            for sid, present in nogoods:
                b.add_slot_nogood(sid, present)
            return b

        for v in range(params.variants):
            if _stopped(params):
                break
            t0 = time.monotonic()
            builder = make_builder()
            st, solver = builder.run(params, v, progress)
            with_rooms: list[Assignment] | None = None
            rounds = 0
            room_s = 0.0
            while st in (cp_model.OPTIMAL, cp_model.FEASIBLE) and with_rooms is None:
                try:
                    assignments = builder.extract(solver)
                    started = time.monotonic()
                    try:
                        with_rooms = assign_rooms(problem, assignments, params.profile, params.reference)
                    finally:
                        room_s += time.monotonic() - started
                except RoomAssignmentError as e:
                    if _stopped(params):
                        break
                    rounds += 1
                    if rounds > MAX_ROOM_ROUNDS:
                        raise
                    if e.cut is not None:
                        cuts.append(e.cut)
                    elif e.nogood is not None:
                        nogoods.append((e.slot_id, e.nogood))
                    if progress:
                        progress(
                            Progress(v + 1, f"аудитории: отсечение {rounds}", time.monotonic() - t0, 0, None, None)
                        )
                    builder = make_builder()
                    st, solver = builder.run(params, v, progress)
            if with_rooms is not None:
                status = Status.OPTIMAL if st == cp_model.OPTIMAL else Status.FEASIBLE
                sched = Schedule(
                    with_rooms,
                    meta={
                        "solver": self.name,
                        "variant": v + 1,
                        "seed": params.seed,
                        "workers": params.workers,
                        "time_limit_s": params.time_limit_s,
                        "mode": params.profile.mode.value,
                        "weights": {c.value: w for c, w in params.profile.weights.items()},
                        "objective": solver.objective_value,
                        "bound": solver.best_objective_bound,
                        "room_cuts": rounds,
                        "room_s": round(room_s, 4),
                    },
                )
                rep = validate(problem, sched, params.profile, params.reference)
                if not rep.ok:  # защитный контур: решатель и валидатор расходятся — это баг
                    raise AssertionError("Валидатор нашёл жёсткие нарушения в решении CP-SAT:\n" + rep.summary())
                result.variants.append(
                    Variant(
                        sched,
                        status,
                        solver.objective_value,
                        solver.best_objective_bound,
                        time.monotonic() - t0,
                        dict(rep.breakdown),
                        rep.total,
                    )
                )
                previous.append(builder.true_literals(solver))
                result.status = status if v == 0 else result.status
                continue
            if v == 0:
                if st == cp_model.INFEASIBLE:
                    result.status = Status.INFEASIBLE
                    if params.diagnose and not _stopped(params):
                        result.diagnostics, result.cause_search = diagnose(problem, params)
                else:
                    result.status = Status.UNKNOWN
                    result.diagnostics = ["За отведённое время не найдено ни одного допустимого расписания."]
            break  # следующий вариант не нашёлся — останавливаемся
        result.stopped = _stopped(params)
        if result.stopped and not result.variants:
            result.status = Status.CANCELLED
            result.diagnostics = ["Расчёт остановлен раньше, чем нашлось первое расписание."]
        return result


# ====================================================================== модель


class _Builder:
    def __init__(self, p: Problem, prof: WeightProfile, reference: Schedule | None, assumptions: bool = False):
        self.p, self.prof, self.reference = p, prof, reference
        self.m = cp_model.CpModel()
        self.units: list[Unit] = []
        self.unit_of_item: dict[str, Unit] = {}
        self.pairs: dict[str, list[Unit]] = defaultdict(list)  # варианты пары по элементу нагрузки
        self.online_pairs: list[Lit] = []
        self.visit_deficits: list[Expr] = []
        self.affected: list[Expr] = []
        self.crit: dict[Crit, list[Expr]] = defaultdict(list)
        self.with_assumptions = assumptions
        #: Наборы аудиторий-отсечения, найденные на этапе 2.
        self.room_cuts: set[frozenset[str]] = set()
        #: литерал-предположение -> человекочитаемое описание (для диагностики)
        self.assumption: dict[int, tuple[Lit, str]] = {}

    # ------------------------------------------------------------ вспомогательное

    def _assume(self, key: str, text: str) -> Lit | None:
        if not self.with_assumptions:
            return None
        lit = self.m.new_bool_var(f"A[{key}]")
        self.assumption[lit.index] = (lit, text)
        return lit

    def _add(self, ct: cp_model.Constraint, lit: Lit | None) -> None:
        if lit is not None:
            ct.only_enforce_if(lit)

    def _or(self, target_name: str, lits: list[Expr], exact: bool) -> Expr:
        """Индикатор OR(lits). exact=False — только нижняя граница (для штрафов)."""
        if not lits:
            return 0
        if len(lits) == 1 and exact:
            return lits[0]
        y = self.m.new_bool_var(target_name)
        for x in lits:
            self.m.add(y >= x)
        if exact:
            self.m.add(y <= sum(lits))
        return y

    def _pos(self, name: str, expr: Expr, ub: int) -> Lit:
        """max(0, expr) снизу: переменная ≥ expr, ≥ 0 (минимизируется целевой)."""
        v = self.m.new_int_var(0, max(ub, 0), name)
        self.m.add(v >= expr)
        return v

    # ------------------------------------------------------------ единицы

    def _make_unit(
        self,
        uid: str,
        items: list[WorkloadItem],
        block: SyncBlock | None = None,
        merged: bool = False,
    ) -> Unit:
        p = self.p
        whole: set[str] = set()
        subs: set[str] = set()
        for it in items:
            w_, s_ = p.occupancy(it)
            whole |= set(w_)
            subs |= set(s_)
        if merged:
            rooms = [frozenset(r.id for r in p.eligible_rooms(items))] if items[0].needs_room else []
            rooms_late = [p.late_ok(items)] if items[0].needs_room else []
            teachers = list(dict.fromkeys(t for it in items for t in it.teacher_ids))
            left, right = items
            other_slots = {s.id for s in self.unit_of_item[right.id].allowed}
            allowed = [s for s in self.unit_of_item[left.id].allowed if s.id in other_slots]
            if rooms and not (left.allow_online and right.allow_online):
                allowed = [
                    s for s in allowed if any(p.room_free(p.room_by_id[r], s.id, rooms_late[0]) for r in rooms[0])
                ]
        else:
            rooms = [frozenset(r.id for r in p.eligible_rooms([it])) for it in items if it.needs_room]
            rooms_late = [it.may_end_early for it in items if it.needs_room]
            teachers = [t for it in items for t in it.teacher_ids]
            allowed = p.allowed_slots(items[0])
        return Unit(
            uid,
            items,
            items[0].pairs_per_cycle,
            teachers,
            whole,
            subs,
            all(it.format is Format.ONLINE for it in items),
            rooms,
            {it.discipline_id for it in items},
            any(p.is_heavy(it) for it in items),
            any(it.double for it in items),
            allowed,
            merged,
            block,
            alt=any(it.is_alt_week for it in items),
            onsite=any(it.needs_room for it in items),
            any_online=any(it.format is Format.ONLINE or it.allow_online for it in items),
            rooms_late=rooms_late,
        )

    @property
    def unit_by_id(self) -> dict[str, Unit]:
        return {u.id: u for u in self.units}

    def _units(self) -> None:
        p = self.p
        for b in p.blocks:
            u = self._make_unit(f"block:{b.id}", [p.item_by_id[i] for i in b.item_ids], block=b)
            self.units.append(u)
            for i in b.item_ids:
                self.unit_of_item[i] = u
        for it in p.items:
            if it.id in p.block_of_item:
                continue
            u = self._make_unit(f"item:{it.id}", [it])
            self.units.append(u)
            self.unit_of_item[it.id] = u
        for mg in p.merges:
            choices = []
            for index, (a, b) in enumerate(p.merge_pairs(mg)):
                pair = self._make_unit(f"merge:{index}:{mg.id}", [a, b], merged=True)
                if not pair.allowed:
                    continue
                pair.active = self.m.new_bool_var(pair.id)
                self.units.append(pair)
                self.pairs[a.id].append(pair)
                self.pairs[b.id].append(pair)
                choices.append(pair.active)
            if choices:
                self.m.add_at_most_one(choices)
                self.crit[Crit.MERGE_USED].extend(choices)
        # Выбор пары заменяет только две одиночные единицы, сразу для всех вхождений цикла.
        for iid, pairs in self.pairs.items():
            self.unit_of_item[iid].active = 1 - sum(pair.active for pair in pairs)

    def _name(self, u: Unit) -> str:
        p = self.p
        it = u.items[0]
        if u.block:
            return f"блок «{u.block.name}»"
        groups = sorted(p.group_by_id[g].name for x in u.items for g in p.item_groups(x))
        return f"«{p.discipline_by_id[it.discipline_id].name}» ({', '.join(groups)})"

    # ------------------------------------------------------------ построение

    def build(self) -> None:
        p, m = self.p, self.m
        self._units()

        for u in self.units:
            wc, bc = u.items[0].weekly_count, u.items[0].blink_count
            for s in u.allowed:
                if wc:
                    u.w[s.id] = m.new_bool_var(f"w[{u.id},{s.id}]")
                if bc:
                    for k in CYCLE_WEEKS:
                        u.b[(s.id, k)] = m.new_bool_var(f"b[{u.id},{s.id},{k.value}]")
            for s in u.allowed:
                for k in CYCLE_WEEKS:
                    terms = [x for x in (u.w.get(s.id), u.b.get((s.id, k))) if x is not None]
                    if len(terms) == 2:
                        m.add(sum(terms) <= 1)
                    u.o[(s.id, k)] = sum(terms) if len(terms) > 1 else terms[0]
                    if any(not p.teachers_allow(it, s.id, k) for it in (u.items if u.is_merged else u.items[:1])):
                        m.add(u.o[(s.id, k)] == 0)
            self._choose_format(u)
            # количество вхождений (с учётом альтернативы «объединено / раздельно»)
            lit = self._assume(u.id, f"разместить {self._name(u)} — {u.n} пар за цикл")
            active = u.active
            if wc:
                self._add(m.add(sum(u.w.values()) == wc * active), lit)
            if bc and u.alt:
                # «через неделю»: выбрать неделю цикла z_k и поставить все пары в неё
                z = {k: m.new_bool_var(f"alt[{u.id},{k.value}]") for k in CYCLE_WEEKS}
                self._add(m.add(sum(z.values()) == active), lit)
                for k in CYCLE_WEEKS:
                    m.add(sum(v for (_, kk), v in u.b.items() if kk is k) == bc * z[k])
                    # парами подряд: каждое вхождение соседствует с другим в тот же день той же недели
                    for sl in u.allowed:
                        nb = [u.b[(x.id, k)] for x in self._neighbours(sl) if (x.id, k) in u.b]
                        m.add(u.b[(sl.id, k)] <= sum(nb))
            elif bc:
                self._add(m.add(sum(u.b.values()) == bc * active), lit)
            # сдвоенная пара: каждое еженедельное вхождение соседствует с другим в тот же день
            if u.double and wc:
                for s in u.allowed:
                    nb = [u.w[x.id] for x in self._neighbours(s) if x.id in u.w]
                    m.add(u.w[s.id] <= sum(nb))

        self._pins()
        self._teachers()
        self._groups()
        self._period_minima()
        self._rooms_aggregate()
        self._reference()

    def _choose_format(self, u: Unit) -> None:
        """Для еженедельной пары выбор один на обе недели, для блока — свой у каждой подгруппы."""
        if not any(it.allow_online for it in u.items):
            return
        batches = [u.items] if u.is_merged else [[it] for it in u.items if it.allow_online]
        for batch in batches:
            rooms = self.p.eligible_rooms(batch)
            for slot in u.allowed:
                sid = slot.id
                room_free = any(self.p.room_free(r, sid, self.p.late_ok(batch)) for r in rooms)
                for k in CYCLE_WEEKS:
                    onsite = room_free and all(
                        self.p.teacher_available(t, sid, Format.IN_PERSON, k) for it in batch for t in it.teacher_ids
                    )
                    remote = self.m.new_bool_var(f"remote[{u.id},{batch[0].id},{sid},{k}]")
                    self.m.add(remote <= u.o[sid, k])
                    if not onsite:
                        self.m.add(remote == u.o[sid, k])
                    for it in batch:
                        if not it.allow_online:
                            self.m.add(remote == 0)
                        u.fallback[it.id, sid, k] = remote
                        self.online_pairs.append(remote)
                if sid in u.w:
                    odd = u.fallback[batch[0].id, sid, Week.ODD]
                    even = u.fallback[batch[0].id, sid, Week.EVEN]
                    self.m.add(odd == even).only_enforce_if(u.w[sid])

    def _period_minima(self) -> None:
        p = self.p
        for kind, key, baseline, items in p.period_minima():
            for week in p.later_week_samples(items):
                minimum = p.period_minimum(kind, key, week, baseline)
                k = p.week_parity(week)
                active = {i for i in items if p.active_in_week(p.item_by_id[i], week)}
                units = [u for u in self.units if any(it.id in active for it in u.items)]
                for day in p.grid.days:
                    occupied = []
                    for slot in p.grid.day_slots(day):
                        terms = [x for u in units if (x := self._occ(u, slot.id, k)) is not None]
                        if kind == "teacher":
                            terms = [
                                u.attending(it, slot.id, k)
                                for u in units
                                for it in u.items
                                if it.id in active and (slot.id, k) in u.o
                            ]
                        if terms:
                            occupied.append(self._or(f"active[{kind},{key},{week},{slot.id}]", terms, exact=True))
                    if not occupied:
                        continue
                    if minimum < baseline or (kind == "teacher" and not p.teacher_minimum(key)[1]):
                        name = f"later_min[{key},{day},{week}]"
                        came = self._or(name, occupied, exact=False)
                        penalty = self._pos(name + "_cost", baseline * came - sum(occupied), baseline)
                        if minimum < baseline:
                            self.visit_deficits.append(penalty)
                        self.crit[Crit.TEACHER_MIN_DAY].append(penalty)
                    else:
                        for slot_used in occupied:
                            self.m.add(sum(occupied) >= minimum * slot_used)

    def _neighbours(self, s: Slot) -> list[Slot]:
        ds = self.p.grid.day_slots(s.day)
        i = ds.index(s)
        return [ds[j] for j in (i - 1, i + 1) if 0 <= j < len(ds)]

    def _occ(self, u: Unit, sid: str, k: Week) -> Expr | None:
        return u.o.get((sid, k))

    def _pins(self) -> None:
        for n, pin in enumerate(self.p.pins):
            u = self.unit_of_item[pin.item_id]
            lit = self._assume(
                f"pin{n}", f"закрепление {self._name(u)} → {self._slot_name(pin.slot_id)} ({pin.week.value})"
            )
            var = u.w.get(pin.slot_id) if pin.week is Week.BOTH else u.b.get((pin.slot_id, pin.week))
            if var is None:  # precheck ловит; на всякий случай — противоречие
                self._add(self.m.add_bool_or([]), lit)
                continue
            self._add(self.m.add(var == 1), lit)
            if pin.room_id:
                for k in CYCLE_WEEKS:
                    remote = u.fallback.get((pin.item_id, pin.slot_id, k))
                    if remote is not None and pin.week in (Week.BOTH, k):
                        self._add(self.m.add(remote == 0), lit)

    def _slot_name(self, sid: str) -> str:
        s = self.p.grid.slot_by_id[sid]
        return f"{DAY_NAMES[s.day]} {s.pair} пара"

    # ------------------------------------------------------------ преподаватели

    def _teacher_gaps(self, scoped: tl.TeacherLimits, units: list[Unit]) -> list[Lit]:
        p = self.p
        teacher = scoped.key
        costs: list[Lit] = []
        target = p.gap_limits.get(teacher)
        ceiling = target.ceiling() if target else None
        days = [p.grid.day_slots(day) for day in p.grid.days]
        if (
            target
            and not scoped.scoped(tl.GAP_EXTENSION)
            and sum(map(len, days)) <= target.per_week
            and all(
                len(slots) <= target.per_day and (not slots or slots[-1].start_min - slots[0].end_min <= target.minutes)
                for slots in days
            )
        ):
            return costs
        ids = {it.id for u in units for it in u.items if teacher in it.teacher_ids}
        for number in scoped.gap_weeks(ids):
            draft = scoped.draft_limits(number)
            limits = draft or ceiling
            parity = p.week_parity(number)
            active = [u for u in units if any(it.id in ids and p.active_in_week(it, number) for it in u.items)]
            if not active:
                continue
            weekly: list[Expr] = []
            for slots in days:
                busy: list[Expr] = [sum(u.o[s.id, parity] for u in active if (s.id, parity) in u.o) for s in slots]
                daily: list[Expr] = []
                for i, left in enumerate(slots):
                    for j in range(i + 2, len(slots)):
                        # Ровно одно окно между занятыми краями без занятий внутри.
                        pair = busy[i] + busy[j] - sum(busy[i + 1 : j]) - 1
                        minutes = slots[j].start_min - left.end_min
                        if limits is None or minutes > limits.minutes:
                            self.m.add(pair <= 0)
                            continue
                        window = self._pos(f"window[{teacher},{number},{left.id},{j}]", pair, 1)
                        daily.append(window)
                        if target and minutes > target.minutes:
                            self.crit[Crit.TEACHER_GAPS].append(window)
                        if draft and (not ceiling or minutes > ceiling.minutes):
                            costs.append(window)
                if limits and daily:
                    self.m.add(sum(daily) <= limits.per_day)
                    weekly.extend(daily)
                    if target and ceiling:
                        self._gap_excess(daily, target.per_day, ceiling.per_day, limits.per_day, costs)
            if limits and weekly:
                self.m.add(sum(weekly) <= limits.per_week)
                if target and ceiling:
                    self._gap_excess(weekly, target.per_week, ceiling.per_week, limits.per_week, costs)
        return costs

    def _gap_excess(self, gaps: list[Expr], target: int, ceiling: int, bound: int, costs: list[Lit]) -> None:
        if bound > target:
            self.crit[Crit.TEACHER_GAPS].append(self._pos("gap_target", sum(gaps) - target, bound - target))
        if bound > ceiling:
            costs.append(self._pos("gap_extension", sum(gaps) - ceiling, bound - ceiling))

    def _teachers(self) -> None:
        p, m = self.p, self.m
        by_t: dict[str, list[Unit]] = defaultdict(list)
        for u in self.units:
            for t in dict.fromkeys(u.teachers):
                by_t[t].append(u)
        cost = self.prof.pref_cost
        for t, units in by_t.items():
            scoped = tl.TeacherLimits(p, t)
            self._scoped_limits(scoped, units)
            self._visit_days(t, units, scoped)
            t_min, min_hard = p.teacher_minimum(t)
            consecutive, required_run = p.teacher_consecutive_limit(t)
            if min_hard and scoped.scoped(tl.MIN_DAY):
                t_min = None
            if required_run and scoped.scoped(tl.CONSEC):
                consecutive = None
            run_lit = None
            if required_run and consecutive is not None:
                run_lit = self._assume(f"tcons:{t}", f"максимум {consecutive} пар подряд у {p.teacher_by_id[t].name}")
            limits = {day: p.teacher_limit(t, day) for day in p.grid.days}
            assumptions = {
                day: self._assume(f"tlim:{t}:{day}", f"{DAY_NAMES[day]}: максимум {n} пар у {p.teacher_by_id[t].name}")
                for day, (n, required) in limits.items()
                if required and n is not None
            }
            min_lit = None
            if min_hard and t_min and t_min > 1:
                min_lit = self._assume(f"tmin:{t}", f"минимум {t_min} пар в день приезда у {p.teacher_by_id[t].name}")
            for k in CYCLE_WEEKS:
                for d in p.grid.days:
                    limit, hard = limits[d]
                    if hard and scoped.scoped(tl.MAX_DAY):
                        limit = None
                    occ: list[Expr] = []
                    onsite: list[Expr] = []
                    for s in p.grid.day_slots(d):
                        for u in units:
                            if u.onsite and (s.id, k) in u.o:
                                member = next(it for it in u.items if t in it.teacher_ids)
                                if member.needs_room:
                                    onsite.append(u.attending(member, s.id, k))
                        terms = [u.teachers.count(t) * u.o[(s.id, k)] for u in units if (s.id, k) in u.o]
                        expr = sum(terms) if terms else 0
                        if terms:
                            m.add(expr <= 1)
                            c = cost.get(p.teacher_pref(t, s.id, k), 0)
                            if c:
                                self.crit[Crit.TEACHER_PREF].append(c * expr)
                        if s.id in p.teacher_by_id[t].prefer_free_from_week:
                            for u in units:
                                if (s.id, k) in u.o and any(
                                    t in it.teacher_ids
                                    and not p.period_allows(t, s.id, p.teaching_weeks(it), k, preferred=True)
                                    for it in u.items
                                ):
                                    self.crit[Crit.TEACHER_PREF].append(cost.get(-1, 0) * u.o[(s.id, k)])
                        occ.append(expr)
                    self._gaps(Crit.TEACHER_GAPS, f"t{t}{d}{k}", occ)
                    if consecutive is not None:
                        for i in range(len(occ) - consecutive):
                            window = occ[i : i + consecutive + 1]
                            if any(isinstance(x, int) and x == 0 for x in window):
                                continue
                            if required_run:
                                self._add(m.add(sum(window) <= consecutive), run_lit)
                            else:
                                name = f"tcons[{t},{d},{k},{i}]"
                                penalty = self._pos(name, sum(window) - consecutive, 1)
                                self.crit[Crit.TEACHER_MAX_CONSEC].append(penalty)
                    if limit is not None and any(not isinstance(e, int) for e in occ):
                        if hard:
                            self._add(m.add(sum(occ) <= limit), assumptions[d])
                        else:
                            self.crit[Crit.TEACHER_MAX_DAY].append(
                                self._pos(f"tmax[{t},{d},{k}]", sum(occ) - limit, len(occ))
                            )
                    # приезд ради одной пары: на площадке 0 < пар < минимума
                    if t_min is not None and t_min > 1 and onsite:
                        came = self._or(f"tcame[{t},{d},{k.value}]", onsite, exact=False)
                        deficit = t_min * came - sum(onsite)
                        if min_hard:
                            self._add(m.add(deficit <= 0), min_lit)
                        else:
                            penalty = self._pos(f"tmin[{t},{d},{k.value}]", deficit, t_min)
                            self.crit[Crit.TEACHER_MIN_DAY].append(penalty)

    def _scoped_limits(self, limits: tl.TeacherLimits, units: list[Unit]) -> None:
        p = self.p
        teacher = limits.key
        costs = self._teacher_gaps(limits, units)

        def constrain(name: str, excess: Expr, delta: int, criterion: Crit) -> None:
            self.m.add(excess <= delta)
            if delta:
                cost = self._pos(name, excess, delta)
                costs.append(cost)
                self.crit[criterion].append(cost)

        for rule in (*tl.DAILY, *tl.WEEKLY):
            if not limits.scoped(rule):
                continue
            for number, active in limits.periods(rule):
                k = p.week_parity(number)
                key = f"{rule}[{teacher},{number}]"
                members = [(u, it) for u in units for it in u.items if it.id in active]
                planned: list[Expr] = []
                visits: list[Expr] = []
                for day in p.grid.days:
                    name = f"{key}:{day}"
                    occ: list[Expr] = []
                    for slot in p.grid.day_slots(day):
                        terms: list[Expr] = []
                        for u, it in members:
                            if (slot.id, k) in u.o:
                                x = u.o[slot.id, k]
                                planned.append(x)
                                terms.append(x if rule in (tl.MAX_DAY, tl.CONSEC) else u.attending(it, slot.id, k))
                        occ.append(self._or(name + slot.id, terms, exact=True))
                    total = sum(occ)
                    if rule in tl.WEEKLY:
                        visits.append(self._or(name, occ, exact=True))
                        continue
                    base = tl.baseline(p, teacher, rule, day)
                    if base is None:
                        continue
                    bound = limits.bound(rule, base, number, day)
                    if rule == tl.MIN_DAY:
                        came = self._or(name, occ, exact=True)
                        constrain(name, base * came - total, base - bound, Crit.TEACHER_MIN_DAY)
                    elif rule == tl.MAX_DAY:
                        constrain(name, total - base, bound - base, Crit.TEACHER_MAX_DAY)
                    else:
                        for i in range(len(occ) - bound):
                            self.m.add(sum(occ[i : i + bound + 1]) <= bound)
                        if bound > base:
                            for i in range(len(occ) - base):
                                constrain(f"{name}:{i}", sum(occ[i : i + base + 1]) - base, 1, Crit.TEACHER_MAX_CONSEC)
                if rule in tl.WEEKLY:
                    base = tl.baseline(p, teacher, rule, None)
                    if base is None:
                        continue
                    bound = limits.bound(rule, base, number)
                    if rule == tl.MIN_DAYS:
                        constrain(
                            key,
                            base * self._or(key, planned, exact=True) - sum(visits),
                            base - bound,
                            Crit.TEACHER_MIN_VISITS,
                        )
                    else:
                        constrain(key, sum(visits) - base, bound - base, Crit.TEACHER_MAX_VISITS)
        if costs:
            touched = self.m.new_bool_var(f"affected[{teacher}]")
            for cost in costs:
                self.m.add(cost == 0).only_enforce_if(touched.negated())
            self.affected.append(touched)
            self.visit_deficits.extend(costs)

    def _visit_days(self, teacher_id: str, units: list[Unit], scoped: tl.TeacherLimits) -> None:
        p = self.p
        teacher = p.teacher_by_id[teacher_id]
        for week, active in p.visit_periods(teacher):
            parity = p.week_parity(week)
            key = f"visits[{teacher_id},{week}]"
            members = [(u, it) for u in units for it in u.items if it.id in active]
            planned: list[Expr] = []
            visits: list[Expr] = []
            for day in p.grid.days:
                onsite: list[Expr] = []
                for slot in p.grid.day_slots(day):
                    for u, it in members:
                        if (slot.id, parity) in u.o:
                            planned.append(u.o[slot.id, parity])
                            onsite.append(u.attending(it, slot.id, parity))
                if onsite:
                    visits.append(self._or(f"{key}:{day}", onsite, exact=True))
            if not planned:
                continue
            total = sum(visits)
            low, high = teacher.min_visit_days, teacher.max_visit_days
            if teacher.min_visit_days_hard and scoped.scoped(tl.MIN_DAYS):
                low = None
            if teacher.max_visit_days_hard and scoped.scoped(tl.MAX_DAYS):
                high = None
            if low is not None:
                # Перевод пары в онлайн не должен отключать обязательный минимум.
                deficit = low * self._or(key + ":planned", planned, exact=True) - total
                if teacher.min_visit_days_hard:
                    lit = self._assume(key + ":min", f"{teacher.name}, неделя {week}: минимум дней приезда {low}")
                    self._add(self.m.add(deficit <= 0), lit)
                else:
                    self.crit[Crit.TEACHER_MIN_VISITS].append(self._pos(key + ":min", deficit, low))
            if high is not None:
                if teacher.max_visit_days_hard:
                    lit = self._assume(key + ":max", f"{teacher.name}, неделя {week}: максимум дней приезда {high}")
                    self._add(self.m.add(total <= high), lit)
                else:
                    self.crit[Crit.TEACHER_MAX_VISITS].append(self._pos(key + ":max", total - high, len(visits)))

    def _gaps(self, crit: Crit, key: str, busy: list[Expr]) -> None:
        """Окна: свободные пары между первой и последней занятой (нижние границы)."""
        live = [i for i, e in enumerate(busy) if not isinstance(e, int)]
        if len(live) < 2 or live[-1] - live[0] < 2:
            return
        lo, hi = live[0], live[-1]
        m = self.m
        pre: list[Expr] = [0] * len(busy)
        suf: list[Expr] = [0] * len(busy)
        for i in range(lo + 1, hi):
            pv = m.new_bool_var(f"pre[{key},{i}]")
            for j in range(lo, i):
                if not isinstance(busy[j], int):
                    m.add(pv >= busy[j])
            pre[i] = pv
            sv = m.new_bool_var(f"suf[{key},{i}]")
            for j in range(i + 1, hi + 1):
                if not isinstance(busy[j], int):
                    m.add(sv >= busy[j])
            suf[i] = sv
            g = m.new_bool_var(f"gap[{key},{i}]")
            m.add(g >= pre[i] + suf[i] - busy[i] - 1)
            self.crit[crit].append(g)

    # ------------------------------------------------------------ группы

    def _groups(self) -> None:
        p, m = self.p, self.m
        cost = self.prof.pref_cost
        gap_min = p.policy.format_gap_min
        for g in p.groups:
            cells = p.group_cells(g.id)
            touching: list[Unit] = []
            cell_units: dict[tuple[str, ...], list[Unit]] = {c: [] for c in cells}
            for u in self.units:
                hit = False
                for c in cells:
                    if g.id in u.whole or any(s in c for s in u.subs):
                        cell_units[c].append(u)
                        hit = True
                if hit:
                    touching.append(u)
            if not touching:
                continue
            course = p.course_by_num.get(g.course)
            lim = course.limits if course else None
            has_online = any(u.any_online for u in touching)
            heavy_units = [u for u in touching if u.heavy]
            lit_lim = (
                self._assume(f"glim:{g.id}", f"жёсткие лимиты в день у группы {g.name}")
                if lim and (lim.max_per_day_hard or lim.min_per_day_hard or lim.max_consecutive_hard)
                else None
            )
            for k in CYCLE_WEEKS:
                for d in p.grid.days:
                    ds = p.grid.day_slots(d)
                    if d == PAVILION_DAY and any(u.items[0].pavilion for u in touching):
                        self._pavilion_day(g.id, touching, k)
                    y: list[Expr] = []
                    y_in: list[Expr] = []
                    y_on: list[Expr] = []
                    hv: list[Expr] = []
                    for s in ds:
                        for c in cells:
                            terms = [x for u in cell_units[c] if (x := self._occ(u, s.id, k)) is not None]
                            if len(terms) > 1:
                                m.add(sum(terms) <= 1)
                        occ_all = [x for u in touching if (x := self._occ(u, s.id, k)) is not None]
                        ys = self._or(f"y[{g.id},{s.id},{k.value}]", occ_all, exact=True)
                        y.append(ys)
                        if not isinstance(ys, int):
                            c = cost.get(p.group_pref(g.id, s.id), 0)
                            if c:
                                self.crit[Crit.GROUP_PREF].append(c * ys)
                        if has_online:
                            y_in.append(
                                self._or(
                                    f"yin[{g.id},{s.id},{k.value}]",
                                    [x for u in touching for x in u.formats(s.id, k, online=False)],
                                    exact=False,
                                )
                            )
                            y_on.append(
                                self._or(
                                    f"yon[{g.id},{s.id},{k.value}]",
                                    [x for u in touching for x in u.formats(s.id, k, online=True)],
                                    exact=False,
                                )
                            )
                        if heavy_units:
                            hv.append(
                                self._or(
                                    f"hv[{g.id},{s.id},{k.value}]",
                                    [x for u in heavy_units if (x := self._occ(u, s.id, k)) is not None],
                                    exact=False,
                                )
                            )
                    key = f"{g.id},{d},{k.value}"
                    if all(isinstance(e, int) for e in y):
                        continue
                    self._gaps(Crit.GROUP_GAPS, "g" + key, y)
                    cnt = sum(y)
                    if has_online:
                        self._formats(key, ds, y_in, y_on, gap_min)
                    if lim:
                        self._day_limits(key, y, cnt, lim, lit_lim)
                    if heavy_units:
                        hm = p.policy.heavy_max_consecutive
                        for i in range(len(ds) - hm):
                            win = hv[i : i + hm + 1]
                            if sum(1 for e in win if not isinstance(e, int)) > hm:
                                self.crit[Crit.HEAVY_CONSEC].append(self._pos(f"hc[{key},{i}]", sum(win) - hm, 1))
                    self._discipline_spread(g.id, key, ds, k, cells, cell_units)

    def _formats(self, key: str, ds: list[Slot], y_in: list[Expr], y_on: list[Expr], gap_min: int) -> None:
        m = self.m
        n = len(ds)
        for q in range(n):
            if isinstance(y_on[q], int):
                continue
            early = [
                pi
                for pi in range(n)
                if not isinstance(y_in[pi], int)
                and ds[pi].start_min < ds[q].start_min
                and ds[q].start_min - ds[pi].end_min < gap_min
            ]
            if early:
                v = m.new_bool_var(f"i2o[{key},{q}]")
                for pi in early:
                    m.add(v >= y_in[pi] + y_on[q] - 1)
                self.crit[Crit.FMT_IN_TO_ONLINE].append(v)
        pairs_o2i = [
            (a, b)
            for a in range(n)
            for b in range(n)
            if ds[a].start_min < ds[b].start_min and not isinstance(y_on[a], int) and not isinstance(y_in[b], int)
        ]
        if pairs_o2i:
            v = m.new_bool_var(f"o2i[{key}]")
            for a, b in pairs_o2i:
                m.add(v >= y_on[a] + y_in[b] - 1)
            self.crit[Crit.FMT_ONLINE_TO_IN].append(v)
        live_in = [e for e in y_in if not isinstance(e, int)]
        live_on = [e for e in y_on if not isinstance(e, int)]
        if live_in and live_on:
            v = m.new_bool_var(f"mix[{key}]")
            for a in live_in:
                for b in live_on:
                    m.add(v >= a + b - 1)
            self.crit[Crit.FMT_MIXED_DAY].append(v)

    def _day_limits(self, key: str, y: list[Expr], cnt: Expr, lim: object, lit: Lit | None) -> None:
        from ..domain import DayLimits

        assert isinstance(lim, DayLimits)
        m = self.m
        n = len(y)
        if lim.max_per_day is not None:
            if lim.max_per_day_hard:
                self._add(m.add(cnt <= lim.max_per_day), lit)
            elif n > lim.max_per_day:
                self.crit[Crit.COURSE_MAX_DAY].append(self._pos(f"cmax[{key}]", cnt - lim.max_per_day, n))
        if lim.min_per_day is not None and lim.min_per_day > 1:
            used = self._or(f"used[{key}]", [e for e in y if not isinstance(e, int)], exact=False)
            if lim.min_per_day_hard:
                self._add(m.add(cnt >= lim.min_per_day * used), lit)
            else:
                self.crit[Crit.COURSE_MIN_DAY].append(
                    self._pos(f"cmin[{key}]", lim.min_per_day * used - cnt, lim.min_per_day)
                )
        if lim.max_consecutive is not None:
            mc = lim.max_consecutive
            for i in range(n - mc):
                win = y[i : i + mc + 1]
                if sum(1 for e in win if not isinstance(e, int)) <= mc:
                    continue
                if lim.max_consecutive_hard:
                    self._add(m.add(sum(win) <= mc), lit)
                else:
                    self.crit[Crit.COURSE_MAX_CONSEC].append(self._pos(f"ccons[{key},{i}]", sum(win) - mc, 1))

    def _pavilion_day(self, group: str, units: list[Unit], week: Week) -> None:
        number = 1 if week == self.p.week_parity(1) else 2
        pavilion: list[Expr] = []
        others: list[Expr] = []
        for unit in units:
            if not any(self.p.active_in_week(it, number) and group in self.p.item_groups(it) for it in unit.items):
                continue
            target = pavilion if unit.items[0].pavilion else others
            for slot in self.p.grid.day_slots(PAVILION_DAY):
                if (term := self._occ(unit, slot.id, week)) is not None:
                    target.append(term)
        if pavilion:
            occupied = self.m.new_bool_var(f"pavilion[{group},{week.value}]")
            self.m.add(sum(pavilion) == occupied)
            if others:
                self.m.add(sum(others) == 0).only_enforce_if(occupied)

    def _discipline_spread(
        self,
        gid: str,
        key: str,
        ds: list[Slot],
        k: Week,
        cells: list[tuple[str, ...]],
        cell_units: dict[tuple[str, ...], list[Unit]],
    ) -> None:
        p = self.p
        base = p.policy.discipline_per_day
        discs: set[str] = set().union(*(u.disciplines for c in cells for u in cell_units[c]))
        for dsc in discs:
            allowed = base
            for c in cells:
                if any(u.double or u.alt for u in cell_units[c] if dsc in u.disciplines):
                    allowed = max(allowed, 2)
            exprs = []
            for c in cells:
                us = [u for u in cell_units[c] if dsc in u.disciplines]
                # верхняя оценка числа вхождений в неделю: если не больше allowed — штрафа не бывает
                if sum(u.items[0].weekly_count + u.items[0].blink_count for u in us) <= allowed:
                    continue
                terms = [x for u in us for s in ds if (x := self._occ(u, s.id, k)) is not None]
                if len(terms) > allowed:
                    exprs.append(sum(terms))
            if exprs:
                ex = self.m.new_int_var(0, len(ds), f"disc[{key},{dsc}]")
                for e in exprs:
                    self.m.add(ex >= e - allowed)
                self.crit[Crit.DISCIPLINE_SPREAD].append(ex)

    # ------------------------------------------------------------ аудитории (агрегированно)

    def _rooms_aggregate(self) -> None:
        """Агрегированные аудитории: в каждом (слот, неделя) для «узких» наборов аудиторий S —
        занятий, которым годятся только аудитории из S, не больше |S| (условие Холла).

        Наборы: все различные множества подходящих аудиторий, их попарные объединения, общее
        объединение и наборы-отсечения, найденные на этапе 2 (``room_cuts``). Для вложенных
        множеств (тип + пороги вместимости) это условие точное; при оборудовании «вкось» этап 2
        может найти узкое место — оно возвращается сюда отсечением, и модель решается снова.
        """
        p = self.p
        needs = self._needs()
        base = {R for _, _, R, _ in needs if R}
        families: dict[tuple[frozenset[str], frozenset[str]], list[frozenset[str]]] = {}
        for s in p.slots:
            av = self._avail(s.id)
            if av not in families:
                fam = {R & a for R in base for a in av} | {S & a for S in self.room_cuts for a in av}
                fam.discard(frozenset())
                lst = sorted(fam, key=len)
                for i, a in enumerate(lst):
                    for b in lst[i + 1 :]:
                        if not (a <= b or b <= a):
                            fam.add(a | b)
                if lst:
                    fam.add(frozenset().union(*lst))
                families[av] = sorted(fam, key=len)
            for S in families[av]:
                self._room_set_constraint(s.id, S, av, needs)

    def _needs(self) -> list[tuple[Unit, WorkloadItem, frozenset[str], bool]]:
        needs: list[tuple[Unit, WorkloadItem, frozenset[str], bool]] = []
        for u in self.units:
            members = [it for it in u.items if it.needs_room]
            if u.is_merged:
                members = members[:1]
            needs.extend((u, it, r, late) for it, r, late in zip(members, u.rooms, u.rooms_late, strict=True))
        return needs

    def _avail(self, sid: str) -> tuple[frozenset[str], frozenset[str]]:
        """Свободные аудитории в слоте: (для обычных занятий, для «можно закончить раньше»)."""
        p = self.p
        return (
            frozenset(r.id for r in p.active_rooms if p.room_free(r, sid)),
            frozenset(r.id for r in p.active_rooms if p.room_free(r, sid, late_ok=True)),
        )

    def _room_set_constraint(
        self,
        sid: str,
        S: frozenset[str],
        av: tuple[frozenset[str], frozenset[str]],
        needs: list[tuple[Unit, WorkloadItem, frozenset[str], bool]],
    ) -> None:
        """Холл для набора S: занятий, которым в этом слоте годятся только аудитории из S, ≤ |S|."""
        for k in CYCLE_WEEKS:
            terms = [
                u.attending(it, sid, k)
                for u, it, rooms, late in needs
                if (sid, k) in u.o and (rooms & av[1 if late else 0]) <= S
            ]
            if len(terms) > len(S):
                self.m.add(sum(terms) <= len(S))

    def add_room_cut(self, S: frozenset[str]) -> None:
        """Отсечение с этапа 2: набор аудиторий S оказался узким — ограничить его во всех слотах."""
        self.room_cuts.add(S)
        needs = self._needs()
        for s in self.p.slots:
            av = self._avail(s.id)
            for a in set(av):
                self._room_set_constraint(s.id, S & a, av, needs)

    def add_slot_nogood(self, sid: str, present: list[tuple[str, Week]]) -> None:
        """Запрет конкретного сочетания занятий в слоте (редкий случай: по неделям аудиторий
        хватает, но еженедельное занятие не может занять одну аудиторию обе недели)."""
        lits = []
        members = set(present)
        for iid, wk in present:
            # В этапе 2 одна пара представлена двумя назначениями в том же слоте.
            u = next(
                (pair for pair in self.pairs.get(iid, []) if all((it.id, wk) in members for it in pair.items)),
                self.unit_of_item[iid],
            )
            var = u.occurrence(sid, wk)
            if var is not None:
                parity = Week.ODD if wk is Week.BOTH else wk
                remote = u.fallback.get((iid, sid, parity))
                if remote is not None:
                    onsite = self.m.new_bool_var(f"onsite[{iid},{sid},{wk}]")
                    self.m.add(onsite <= var)
                    self.m.add(onsite <= 1 - remote)
                    self.m.add(onsite >= var - remote)
                    lits.append(onsite)
                else:
                    lits.append(var)
        lits = list({v.index: v for v in lits}.values())
        if lits:
            self.m.add(sum(lits) <= len(lits) - 1)

    # ------------------------------------------------------------ пересборка

    def _reference(self) -> None:
        if self.reference is None:
            return
        # Подсказываем фактическую пару эталона. Изменения считаем по каждому элементу:
        # смена партнёра сама по себе не означает переноса занятия.
        by_item: dict[str, set[tuple[Week, str]]] = defaultdict(set)
        for a in self.reference.assignments:
            by_item[a.item_id].add((a.week, a.slot_id))
        merged_unit: dict[str, Unit] = {}
        for pair in self.units:
            if not pair.is_merged:
                continue
            left, right = pair.items
            together = bool(by_item[left.id]) and by_item[left.id] == by_item[right.id]
            self.m.add_hint(pair.active, int(together))
            if together:
                merged_unit[left.id] = merged_unit[right.id] = pair
        hinted: set[int] = set()  # одна переменная — одна подсказка (повтор делает модель некорректной)
        for a in self.reference.assignments:
            unit = self.unit_of_item.get(a.item_id)
            if unit is None:
                self.crit[Crit.CHANGES].append(1)
                continue
            choices = [unit, *self.pairs.get(a.item_id, [])]
            kept = sum(v for u in choices if (v := u.occurrence(a.slot_id, a.week)) is not None)
            self.crit[Crit.CHANGES].append(1 - kept)
            var = merged_unit.get(a.item_id, unit).occurrence(a.slot_id, a.week)
            if var is not None and var.index not in hinted:
                hinted.add(var.index)
                self.m.add_hint(var, 1)

    def forbid_close_to(self, keys: list[tuple[str, str, Week]], k: int) -> None:
        """Вариант должен отличаться от прежнего минимум на k назначений."""
        lits: list[Expr] = []
        for uid, sid, wk in keys:
            u = self.unit_by_id[uid]
            var = u.w.get(sid) if wk is Week.BOTH else u.b.get((sid, wk))
            if var is not None:
                lits.append(var)
        k = max(1, min(k, len(keys)))
        self.m.add(sum(lits) <= len(keys) - k)

    def true_literals(self, solver: cp_model.CpSolver) -> list[tuple[str, str, Week]]:
        out: list[tuple[str, str, Week]] = []
        for u in self.units:
            out += [(u.id, sid, Week.BOTH) for sid, v in u.w.items() if solver.value(v)]
            out += [(u.id, sid, k) for (sid, k), v in u.b.items() if solver.value(v)]
        return out

    # ------------------------------------------------------------ целевая функция и запуск

    def _expr(self, crits: Iterable[Crit]) -> Expr:
        terms = []
        for c in crits:
            w = self.prof.weight(c)
            if w and self.crit.get(c):
                terms.append(w * sum(self.crit[c]))
        return sum(terms) if terms else 0

    def run(
        self, params: SolveParams, variant: int, progress: ProgressCallback | None
    ) -> tuple[Any, cp_model.CpSolver]:
        levels = self.prof.slot_levels()
        budget = params.time_limit_s
        t_start = time.monotonic()
        st, solver = cp_model.UNKNOWN, cp_model.CpSolver()
        # Фаза 0: найти ЛЮБОЕ допустимое расписание без целевой функции — на тесных
        # задачах это в разы быстрее, чем искать первое решение сразу с оптимизацией.
        # Найденное решение становится подсказкой (hint) для оптимизации.
        self.m.clear_objective()

        def phase0(limit: float, fix_hint: bool) -> tuple[Any, cp_model.CpSolver]:
            sol = cp_model.CpSolver()
            sol.parameters.max_time_in_seconds = limit
            sol.parameters.num_workers = params.workers
            sol.parameters.random_seed = params.seed + variant
            sol.parameters.log_search_progress = params.log_search
            # пересборка: сначала пробуем достроить ровно эталон (если он ещё допустим —
            # мгновенно получаем полную подсказку и стартуем с нулём отличий)
            sol.parameters.fix_variables_to_their_hinted_value = fix_hint
            st0 = _solve(sol, self.m, params.stop)
            if st0 == cp_model.MODEL_INVALID:
                raise RuntimeError("Модель CP-SAT некорректна — это ошибка в коде решателя: " + self.m.validate())
            return st0, sol

        fst, feas = cp_model.UNKNOWN, cp_model.CpSolver()
        if self.reference is not None:
            fst, feas = phase0(max(1.0, min(10.0, 0.2 * budget)), fix_hint=True)
        if fst not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            fst, feas = phase0(max(1.0, 0.4 * budget), fix_hint=False)
        if fst == cp_model.INFEASIBLE:
            return fst, feas
        if fst in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            st, solver = fst, feas  # если оптимизацию остановят до первого решения — останется это
            self.m.clear_hints()
            self._hint_from(feas)
            if progress:
                progress(Progress(variant + 1, "первое допустимое", feas.wall_time, 1, None, None))
        priorities: list[tuple[str, Expr]] = []
        if self.online_pairs:
            priorities.append(("минимум переводов в онлайн", sum(self.online_pairs)))
        if self.affected:
            priorities.append(("минимум затронутых преподавателей", sum(self.affected)))
        if self.visit_deficits:
            priorities.append(("минимум отступлений", sum(self.visit_deficits)))
        stages = len(priorities) + len(levels)
        proven = True
        for li in range(stages):
            if _stopped(params):
                break
            if li < len(priorities):
                stage, obj = priorities[li]
            else:
                stage = f"уровень {li + 1}/{stages}" if stages > 1 else "слоты"
                obj = self._expr(levels[li - len(priorities)])
            self.m.clear_objective()
            self.m.minimize(obj)
            remaining = budget - (time.monotonic() - t_start)
            share = remaining / (stages - li)
            previous_status, previous_solver = st, solver
            solver = cp_model.CpSolver()
            solver.parameters.max_time_in_seconds = max(share, 1.0)
            solver.parameters.num_workers = params.workers
            solver.parameters.random_seed = params.seed + variant
            solver.parameters.log_search_progress = params.log_search
            cb = _Callback(variant, stage, progress)
            st = _solve(solver, self.m, params.stop, cb)
            if priorities:
                if st == cp_model.UNKNOWN and previous_status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                    return cp_model.FEASIBLE, previous_solver
                proven = proven and st == cp_model.OPTIMAL
                if st == cp_model.OPTIMAL and (not proven or _stopped(params)):
                    st = cp_model.FEASIBLE
            if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE) or _stopped(params):
                break  # при остановке — берём лучшее найденное на этом уровне
            if li < stages - 1:
                best = round(solver.objective_value)
                self.m.add(obj <= best)
                self.m.clear_hints()
                self._hint_from(solver)
        return st, solver

    def _hint_from(self, solver: cp_model.CpSolver) -> None:
        """Полная подсказка: значения ВСЕХ переменных найденного решения.

        Неполная подсказка (только w/b) заставляет CP-SAT достраивать индикаторы,
        и на больших задачах он может не успеть; полная — сразу допустимое решение.
        """
        for i in range(len(self.m.proto.variables)):
            v = self.m.get_int_var_from_proto_index(i)
            self.m.add_hint(v, solver.value(v))

    def extract(self, solver: cp_model.CpSolver) -> list[Assignment]:
        out: list[Assignment] = []
        for u in self.units:
            for sid, v in u.w.items():
                if solver.value(v):
                    for it in u.items:
                        online = bool(solver.value(u.fallback.get((it.id, sid, Week.ODD), 0)))
                        out.append(Assignment(it.id, Week.BOTH, sid, online_fallback=online))
            for (sid, k), v in u.b.items():
                if solver.value(v):
                    for it in u.items:
                        online = bool(solver.value(u.fallback.get((it.id, sid, k), 0)))
                        out.append(Assignment(it.id, k, sid, online_fallback=online))
        return out


class _Callback(cp_model.CpSolverSolutionCallback):
    def __init__(self, variant: int, stage: str, progress: ProgressCallback | None):
        super().__init__()
        self.variant, self.stage, self.progress = variant, stage, progress
        self.count = 0

    def on_solution_callback(self) -> None:
        self.count += 1
        if self.progress:
            self.progress(
                Progress(
                    self.variant + 1,
                    self.stage,
                    self.wall_time,
                    self.count,
                    self.objective_value,
                    self.best_objective_bound,
                )
            )


# ====================================================================== диагностика


def diagnose(problem: Problem, params: SolveParams) -> tuple[list[str], str]:
    """Достаточное множество конфликтующих требований. Сокращение ограничено по времени."""
    deadline = time.monotonic() + params.diagnose_time_s
    b = _Builder(problem, params.profile, None, assumptions=True)
    b.build()
    lits = [lit for lit, _ in b.assumption.values()]

    def infeasible(core: list[Lit], limit: float) -> bool | None:
        b.m.clear_assumptions()
        b.m.add_assumptions(core)
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds = limit
        s.parameters.num_workers = params.workers
        st = s.solve(b.m)
        if st == cp_model.INFEASIBLE:
            core[:] = [b.assumption[i][0] for i in s.sufficient_assumptions_for_infeasibility()] or core
            return True
        if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return False
        return None

    core = list(lits)
    b.m.clear_objective()
    res = infeasible(core, max(0.0, deadline - time.monotonic()))
    if res is not True or not core:
        return ["Поиск причин ограничен. Конкретный набор конфликтующих требований не установлен."], "limited"
    # жадная минимизация: убираем по одному, пока противоречие сохраняется
    limited = False
    i = 0
    while i < len(core) and time.monotonic() < deadline and not _stopped(params):
        trial = core[:i] + core[i + 1 :]
        r = infeasible(trial, max(0.0, min(5.0, deadline - time.monotonic())))
        if r is True:
            core = trial
        else:
            limited |= r is None
            i += 1
    limited |= i < len(core)
    if not core:
        return ["Конфликт сохраняется без проверяемых требований. Набор причин не выделен."], "limited"
    texts = [b.assumption[lit.index][1] for lit in core]
    header = "Эти требования нельзя выполнить одновременно:"
    if limited:
        header = "Поиск причин ограничен. Минимальность набора не установлена. " + header
    return [header, *[f"  • {t}" for t in sorted(texts)]], "limited" if limited else "conflict"
