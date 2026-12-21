"""Доменная модель задачи расписания (без веба, без решателя).

Всё, что нужно решателю и валидатору, описано здесь простыми dataclass'ами.
Django-модели (этап 4) будут собирать из БД ровно такой же объект `Problem`,
поэтому ядро не зависит ни от ORM, ни от конкретного решателя.

Соглашения
----------
* Идентификаторы — строки. В БД это будут первичные ключи, приведённые к str.
* Слот — пара (день, номер пары); id слота имеет вид ``"<день>-<пара>"``,
  день 1 = понедельник ... 6 = суббота. Воскресенья нет никогда.
* Двухнедельный цикл: неделя ``ODD`` (нечётная) и ``EVEN`` (чётная).
  Занятие с ``Week.BOTH`` стоит в слоте каждую неделю, ``ODD``/``EVEN`` —
  «мигающая» пара.
* Нагрузка элемента задаётся числом пар ЗА ЦИКЛ: ``n // 2`` еженедельных
  вхождений и ``n % 2`` мигающих (например, 3 = 1 еженедельная + 1 мигающая).
* Шкала предпочтений: -2 не могу (жёсткий запрет), -1 нежелательно,
  0 всё равно, +1 удобно, +2 очень хочу.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cached_property
from itertools import combinations, pairwise, product

from .constraints import FIRST_LATER_WEEK, VISIT_BASELINE, VISIT_FLOOR, VISIT_MINIMUM
from .teacher_limits import MIN_DAY, TeacherAllowance, TeacherLimits
from .teacher_limits import allowance_error as teacher_allowance_error

# ---------------------------------------------------------------- перечисления


class Week(StrEnum):
    BOTH = "both"  # еженедельная пара
    ODD = "odd"  # только по нечётным неделям
    EVEN = "even"  # только по чётным неделям


#: Недели цикла в фиксированном порядке; индекс используется в решателе.
CYCLE_WEEKS: tuple[Week, Week] = (Week.ODD, Week.EVEN)
PAVILION_DAY = 3  # среда


def weeks_of(week: Week) -> tuple[Week, ...]:
    """Какие недели цикла занимает назначение."""
    return CYCLE_WEEKS if week is Week.BOTH else (week,)


class Format(StrEnum):
    IN_PERSON = "in_person"  # очно: нужна аудитория
    ONLINE = "online"  # онлайн: аудитория не нужна


class WeekPattern(StrEnum):
    """Как пары за двухнедельный цикл раскладываются по неделям."""

    #: n // 2 еженедельных пар + n % 2 мигающих (3 = одна каждую неделю + одна мигающая).
    AUTO = "auto"
    #: «Через неделю»: все n пар — в одну неделю цикла (решатель выбирает, в какую),
    #: парами подряд в один день; в другую неделю — ничего. Кафедра кино: дисциплина
    #: 1 пара в неделю → 2 пары подряд раз в две недели, чтобы преподаватель приезжал
    #: на две пары, а не на одну.
    ALT_WEEK = "alt_week"


class LessonKind(StrEnum):
    LECTURE = "lecture"
    PRACTICE = "practice"
    LAB = "lab"


class Level(StrEnum):
    COLLEGE = "college"
    UNIVERSITY = "university"


PREF_MIN, PREF_MAX = -2, 2
PREF_FORBIDDEN = -2
PREF_ONLINE_ONLY = -3

DAY_NAMES = {1: "Пн", 2: "Вт", 3: "Ср", 4: "Чт", 5: "Пт", 6: "Сб"}


def slot_id(day: int, pair: int) -> str:
    return f"{day}-{pair}"


def _hm(text: str) -> int:
    """'09:30' -> минуты от полуночи."""
    h, m = text.split(":")
    return int(h) * 60 + int(m)


# ---------------------------------------------------------------- время


@dataclass(frozen=True)
class PairTime:
    number: int
    start: str  # "HH:MM", МСК
    end: str

    @property
    def start_min(self) -> int:
        return _hm(self.start)

    @property
    def end_min(self) -> int:
        return _hm(self.end)


@dataclass(frozen=True)
class Slot:
    id: str
    day: int
    pair: int
    start_min: int
    end_min: int
    index: int  # порядковый номер в сетке (для массивов)


DEFAULT_PAIRS: tuple[PairTime, ...] = (
    PairTime(1, "09:30", "11:00"),
    PairTime(2, "11:10", "12:40"),
    PairTime(3, "12:50", "14:20"),  # обед 14:20–15:00
    PairTime(4, "15:00", "16:30"),
    PairTime(5, "16:40", "18:10"),
    PairTime(6, "18:20", "19:50"),
    PairTime(7, "20:00", "21:30"),
)


@dataclass
class TimeGrid:
    """Настраиваемая сетка: учебные дни и список пар с реальным временем."""

    days: list[int] = field(default_factory=lambda: [1, 2, 3, 4, 5])
    pairs: list[PairTime] = field(default_factory=lambda: list(DEFAULT_PAIRS))

    def __post_init__(self) -> None:
        if 7 in self.days:
            raise ValueError("Воскресенье (день 7) не может быть учебным")
        if any(d < 1 or d > 6 for d in self.days):
            raise ValueError(f"Недопустимые дни сетки: {self.days}")
        nums = [p.number for p in self.pairs]
        if len(set(nums)) != len(nums):
            raise ValueError("Номера пар в сетке повторяются")
        ordered = sorted(self.pairs, key=lambda p: p.start_min)
        for a, b in pairwise(ordered):
            if a.end_min > b.start_min:
                raise ValueError(f"Пары {a.number} и {b.number} пересекаются по времени")

    @property
    def saturday(self) -> bool:
        return 6 in self.days

    @cached_property
    def slots(self) -> list[Slot]:
        out: list[Slot] = []
        for day in sorted(self.days):
            for p in sorted(self.pairs, key=lambda x: x.start_min):
                out.append(Slot(slot_id(day, p.number), day, p.number, p.start_min, p.end_min, len(out)))
        return out

    @cached_property
    def slot_by_id(self) -> dict[str, Slot]:
        return {s.id: s for s in self.slots}

    def day_slots(self, day: int) -> list[Slot]:
        """Слоты дня в порядке времени."""
        return [s for s in self.slots if s.day == day]

    def next_in_day(self, slot: Slot) -> Slot | None:
        ds = self.day_slots(slot.day)
        i = ds.index(slot)
        return ds[i + 1] if i + 1 < len(ds) else None


@dataclass
class Semester:
    name: str = "Семестр"
    start_date: dt.date = dt.date(2026, 9, 1)
    #: Чётность первой учебной недели семестра — для экспорта и календаря.
    first_week: Week = Week.ODD
    grid: TimeGrid = field(default_factory=TimeGrid)
    end_date: dt.date | None = None

    @property
    def final_week(self) -> int | None:
        if self.end_date is None:
            return None
        monday = self.start_date - dt.timedelta(days=self.start_date.weekday())
        return (self.end_date - monday).days // 7 + 1

    def __post_init__(self) -> None:
        if self.first_week is Week.BOTH:
            raise ValueError("Первая неделя семестра должна быть ODD или EVEN")


# ---------------------------------------------------------------- справочники


@dataclass
class DayLimits:
    """Лимиты пар в день. None = не ограничено. *_hard — жёсткое ограничение."""

    max_per_day: int | None = None
    max_per_day_hard: bool = False
    min_per_day: int | None = None  # минимум пар в учебный (непустой) день
    min_per_day_hard: bool = False
    max_consecutive: int | None = None
    max_consecutive_hard: bool = False


@dataclass
class Course:
    number: int
    level: Level = Level.COLLEGE
    limits: DayLimits = field(default_factory=DayLimits)
    prefs: dict[str, int] = field(default_factory=dict)  # slot_id -> -2..2


@dataclass
class Group:
    id: str
    name: str
    course: int
    size: int
    prefs_override: dict[str, int] = field(default_factory=dict)  # перекрывает сетку курса


@dataclass
class Subgroup:
    """Подгруппа. Подгруппы одного деления (partition) не пересекаются по студентам;
    подгруппы разных делений одной группы пересекаются и конфликтуют между собой."""

    id: str
    group_id: str
    name: str
    size: int
    partition: str = "default"


@dataclass(frozen=True)
class DayLimit:
    maximum: int | None = None  # None отключает лимит только для этого дня
    hard: bool = False


@dataclass
class Teacher:
    id: str
    name: str
    email: str = ""
    prefs: dict[str, int] = field(default_factory=dict)  # общие значения на обе недели
    max_per_day: int | None = None  # None -> Policy.teacher_max_per_day
    max_per_day_hard: bool = False
    #: Оборудование, без которого преподаватель не может вести (жёстко, для всех его занятий
    #: на площадке): коды из справочника оборудования — «проектор», «компьютеры с RTX» и т.п.
    required_equipment: list[str] = field(default_factory=list)
    #: Личные предпочтения аудиторий (мягко): id аудиторий.
    preferred_rooms: list[str] = field(default_factory=list)
    free_from_week: dict[str, int] = field(default_factory=dict)
    prefer_free_from_week: dict[str, int] = field(default_factory=dict)
    minimum_mode: str = "inherit"
    onsite_minimum: int | None = None
    weekday_limits: dict[int, DayLimit] = field(default_factory=dict)
    consecutive_mode: str = "inherit"
    max_consecutive: int | None = None
    min_visit_days: int | None = None
    min_visit_days_hard: bool = False
    max_visit_days: int | None = None
    max_visit_days_hard: bool = False
    odd_prefs: dict[str, int] = field(default_factory=dict)
    even_prefs: dict[str, int] = field(default_factory=dict)
    forbid_allowances: bool = False


@dataclass
class Discipline:
    id: str
    name: str
    difficulty: int = 0  # >= Policy.heavy_threshold -> «тяжёлая»
    department: str = ""


@dataclass
class RoomType:
    id: str
    name: str


def room_has_pc(type_id: str, equipment: Iterable[str]) -> bool:
    return type_id == "computer" or not {"pc", "pc_rtx"}.isdisjoint(equipment)


def room_type_allowed(required: str | None, actual: str, policy: str) -> bool:
    return (
        not required
        or required == actual
        or (policy == "prefer_without" and required == "lecture" and actual == "computer")
    )


@dataclass
class Room:
    id: str
    name: str
    capacity: int
    type_id: str
    building: str = ""
    active: bool = True
    #: Коды оборудования аудитории.
    equipment: list[str] = field(default_factory=list)
    #: Слоты, в которые аудитория занята не нами (другая площадка, школа, мероприятие) — жёстко.
    blocked: list[str] = field(default_factory=list)
    #: Площадка закрывается в это время (минуты от полуночи); None — без ограничения. Пары,
    #: которые заканчиваются позже, в аудитории не ставятся, кроме занятий «можно закончить раньше».
    closes_min: int | None = None

    @property
    def has_pc(self) -> bool:
        return room_has_pc(self.type_id, self.equipment)


# ---------------------------------------------------------------- нагрузка


@dataclass
class WorkloadItem:
    """Элемент нагрузки — центральная сущность.

    Участники: группы целиком и/или подгруппы. Несколько групп — фиксированный поток.
    """

    id: str
    discipline_id: str
    teacher_ids: list[str]
    pairs_per_cycle: int
    kind: LessonKind = LessonKind.PRACTICE
    group_ids: list[str] = field(default_factory=list)
    subgroup_ids: list[str] = field(default_factory=list)
    format: Format = Format.IN_PERSON
    room_type_id: str | None = None  # обязателен для очных
    #: Численность вручную (языковые подгруппы внутри синхронного блока).
    headcount: int | None = None
    #: [уточнить] Сдвоенная пара: еженедельные вхождения ставятся подряд в один день.
    double: bool = False
    priority: int = 0
    #: Короткая подпись для отображения (например, уровень языковой подгруппы «B1»).
    label: str = ""
    week_pattern: WeekPattern = WeekPattern.AUTO
    #: Онлайн-занятие, которое преподаватель ведёт с площадки: студенты дома (для них это
    #: онлайн), но преподавателю бронируется аудитория (дистант кафедры ПиУП).
    teacher_in_room: bool = False
    #: Оборудование, нужное самому занятию (дополнительно к требованиям преподавателя).
    required_equipment: list[str] = field(default_factory=list)
    #: Можно закончить раньше конца пары, к закрытию площадки (киноклуб и т. п.): такому занятию
    #: разрешена пара, которая начинается до закрытия, но заканчивается после.
    may_end_early: bool = False
    teaching_weeks: int | None = None
    allow_online: bool = False
    required_room_id: str | None = None
    pc_policy: str = "any"
    department: str = ""
    pavilion: bool = False

    def accepts_type(self, type_id: str) -> bool:
        return room_type_allowed(self.room_type_id, type_id, self.pc_policy)

    def merge_key(self) -> tuple[object, ...]:
        """Общие свойства набора кандидатов. Конкретный кабинет проверяется для выбранной пары."""
        return (
            self.discipline_id,
            tuple(sorted(self.teacher_ids)),
            self.pairs_per_cycle,
            self.format,
            self.room_type_id,
            self.week_pattern,
            self.double,
            self.teacher_in_room,
            self.pavilion,
        )

    @property
    def is_alt_week(self) -> bool:
        return self.week_pattern is WeekPattern.ALT_WEEK

    @property
    def weekly_count(self) -> int:
        return 0 if self.is_alt_week else self.pairs_per_cycle // 2

    @property
    def blink_count(self) -> int:
        return self.pairs_per_cycle if self.is_alt_week else self.pairs_per_cycle % 2

    @property
    def consecutive(self) -> bool:
        """Вхождения ставятся парами подряд в один день (сдвоенная или «через неделю»)."""
        return self.double or self.is_alt_week

    @property
    def needs_room(self) -> bool:
        return self.format is Format.IN_PERSON or self.teacher_in_room


@dataclass
class Merge:
    """Набор кандидатов. На весь цикл можно выбрать одну пару групп или оставить все отдельно."""

    id: str
    item_ids: list[str]


@dataclass
class SyncBlock:
    """Синхронный блок (языковой): все элементы стоят в одних и тех же слотах.

    ``group_ids`` — группы, которые «распускаются» и заняты во всех слотах блока.
    Элементы блока — языковые подгруппы со своими преподавателями, численностью
    (``headcount``) и требованием к аудитории. Занятость студентов задаёт блок,
    а не участники элементов.
    """

    id: str
    name: str
    group_ids: list[str]
    item_ids: list[str]
    teaching_weeks: int | None = None


@dataclass
class Pin:
    """Закрепление: вхождение элемента нагрузки -> слот (и, опционально, аудитория)."""

    item_id: str
    week: Week
    slot_id: str
    room_id: str | None = None


# ---------------------------------------------------------------- политика


@dataclass
class Policy:
    """Правила, относящиеся к учебному заведению (не к запуску решателя)."""

    #: Очно -> онлайн: минимальный разрыв (минуты) между концом очной и началом онлайн.
    format_gap_min: int = 90
    #: Сколько пар одной дисциплины у группы в день без штрафа.
    discipline_per_day: int = 1
    #: Сложность, начиная с которой дисциплина считается «тяжёлой».
    heavy_threshold: int = 2
    #: Сколько тяжёлых пар подряд без штрафа.
    heavy_max_consecutive: int = 2
    #: [уточнить] Лимит пар в день для преподавателя по умолчанию.
    teacher_max_per_day: int | None = 5
    teacher_max_per_day_hard: bool = False
    #: [уточнить] Минимум пар в день, когда преподаватель приезжает: чтобы не
    #: ездить ради одной пары. None — критерий выключен. Онлайн-пары из дома не считаются.
    teacher_min_per_day: int | None = 2
    #: Академических часов в одной паре — для отчёта «часы к табелю».
    hours_per_pair: int = 2
    #: Учитывать вместимость аудиторий как жёсткое ограничение. Выключено — численность
    #: групп и места в аудиториях не мешают ни расстановке, ни потокам (посещаемость не
    #: 100%); при выборе аудитории размер остаётся лишь мягким ориентиром «по росту».
    check_capacity: bool = True
    teacher_min_per_day_hard: bool = False
    teacher_max_consecutive: int | None = None
    teacher_max_consecutive_hard: bool = False


# ---------------------------------------------------------------- задача


@dataclass(frozen=True)
class VisitAllowance:
    """Разовая уступка по унаследованному минимуму в день приезда."""

    teacher_id: str
    from_week: int
    minimum: int = VISIT_FLOOR


@dataclass(frozen=True)
class GapLimits:
    minutes: int
    per_day: int
    per_week: int
    max_minutes: int | None = None
    max_per_day: int | None = None
    max_per_week: int | None = None

    def ceiling(self) -> GapLimits:
        return GapLimits(
            self.max_minutes or self.minutes,
            self.max_per_day or self.per_day,
            self.max_per_week or self.per_week,
        )

    def __post_init__(self) -> None:
        if min(self.minutes, self.per_day, self.per_week) < 1:
            raise ValueError("Лимиты окон должны быть положительными")
        for target, maximum in (
            (self.minutes, self.max_minutes),
            (self.per_day, self.max_per_day),
            (self.per_week, self.max_per_week),
        ):
            if maximum is not None and maximum <= target:
                raise ValueError("Допустимый максимум должен быть выше основного лимита")


@dataclass
class Problem:
    semester: Semester
    courses: list[Course]
    groups: list[Group]
    teachers: list[Teacher]
    disciplines: list[Discipline]
    room_types: list[RoomType]
    rooms: list[Room]
    items: list[WorkloadItem]
    subgroups: list[Subgroup] = field(default_factory=list)
    merges: list[Merge] = field(default_factory=list)
    blocks: list[SyncBlock] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)
    policy: Policy = field(default_factory=Policy)

    visit_allowance: VisitAllowance | None = None
    teacher_allowances: list[TeacherAllowance] = field(default_factory=list)
    gap_limits: dict[str, GapLimits] = field(default_factory=dict)

    def allowance_error(self) -> str | None:
        rule = self.visit_allowance
        if rule is None:
            return teacher_allowance_error(self)
        if self.teacher_allowances:
            return "Не совмещайте visit_allowance и teacher_allowances"
        teacher = self.teacher_by_id.get(rule.teacher_id)
        if teacher is None or not any(rule.teacher_id in item.teacher_ids for item in self.items):
            return "Преподаватель отсутствует в нагрузке семестра"
        if teacher.forbid_allowances:
            return "Установлен личный запрет на отступления"
        if teacher.minimum_mode != "inherit" or self.teacher_minimum(teacher.id) != (VISIT_BASELINE, True):
            return "Уступка доступна только при унаследованном обязательном минимуме 2"
        if (
            rule.minimum != VISIT_FLOOR
            or rule.from_week < FIRST_LATER_WEEK
            or (self.semester.final_week is not None and rule.from_week > self.semester.final_week)
        ):
            return "Можно разрешить одну пару после первых двух недель в пределах семестра"
        return None

    def period_minimum(self, kind: str, key: str, week: int, baseline: int) -> int:
        rule = self.visit_allowance
        if kind == "teacher" and rule and rule.teacher_id == key and week >= rule.from_week:
            # Даже для повреждённого снимка личный предел остаётся обязательным.
            if self.teacher_by_id[key].minimum_mode != "inherit" or self.teacher_by_id[key].forbid_allowances:
                return baseline
            return VISIT_MINIMUM.minimum(baseline, rule.minimum)
        return baseline

    # ---- индексы (problem считается неизменяемым после построения)

    @property
    def grid(self) -> TimeGrid:
        return self.semester.grid

    @property
    def slots(self) -> list[Slot]:
        return self.grid.slots

    @cached_property
    def course_by_num(self) -> dict[int, Course]:
        return {c.number: c for c in self.courses}

    @cached_property
    def group_by_id(self) -> dict[str, Group]:
        return {g.id: g for g in self.groups}

    @cached_property
    def subgroup_by_id(self) -> dict[str, Subgroup]:
        return {s.id: s for s in self.subgroups}

    @cached_property
    def teacher_by_id(self) -> dict[str, Teacher]:
        return {t.id: t for t in self.teachers}

    @cached_property
    def discipline_by_id(self) -> dict[str, Discipline]:
        return {d.id: d for d in self.disciplines}

    @cached_property
    def room_by_id(self) -> dict[str, Room]:
        return {r.id: r for r in self.rooms}

    @cached_property
    def item_by_id(self) -> dict[str, WorkloadItem]:
        return {i.id: i for i in self.items}

    @cached_property
    def block_of_item(self) -> dict[str, SyncBlock]:
        return {iid: b for b in self.blocks for iid in b.item_ids}

    @cached_property
    def merge_of_item(self) -> dict[str, Merge]:
        return {iid: m for m in self.merges for iid in m.item_ids}

    def merge_pairs(self, merge: Merge) -> Iterable[tuple[WorkloadItem, WorkloadItem]]:
        """Закрепление исключает только его владельца. Явные потоки и подгруппы не расширяем."""
        pinned = {pin.item_id for pin in self.pins}
        candidates = []
        for iid in merge.item_ids:
            if iid in pinned or iid in self.block_of_item:
                continue
            it = self.item_by_id.get(iid)
            if it and len(it.group_ids) == 1 and not it.subgroup_ids:
                candidates.append(it)
        for a, b in combinations(candidates, 2):
            ga, gb = self.group_by_id[a.group_ids[0]], self.group_by_id[b.group_ids[0]]
            if ga.id != gb.id and ga.course == gb.course and a.merge_key() == b.merge_key():
                yield a, b

    @cached_property
    def active_rooms(self) -> list[Room]:
        return [r for r in self.rooms if r.active]

    # ---- производные величины

    def item_size(self, item: WorkloadItem) -> int:
        """Численность участников занятия (для вместимости аудитории)."""
        if item.headcount is not None:
            return item.headcount
        return sum(self.group_by_id[g].size for g in item.group_ids) + sum(
            self.subgroup_by_id[s].size for s in item.subgroup_ids
        )

    def room_need(self, items: list[WorkloadItem]) -> int:
        """Сколько мест нужно в аудитории занятию (одному элементу или объединённым).

        Очное — суммарная численность участников; онлайн с бронью — одно место
        (в аудитории только преподаватель).
        """
        in_person = [it for it in items if it.format is Format.IN_PERSON]
        if in_person:
            return sum(self.item_size(it) for it in in_person)
        return 1 if any(it.teacher_in_room for it in items) else 0

    def fits(self, room: Room, need: int) -> bool:
        """Хватает ли мест (всегда да, если вместимость не учитывается)."""
        return not self.policy.check_capacity or room.capacity >= need

    def required_equipment(self, items: list[WorkloadItem]) -> set[str]:
        """Оборудование занятия: требования элементов и всех их преподавателей."""
        req: set[str] = set()
        for it in items:
            req |= set(it.required_equipment)
            for t in it.teacher_ids:
                if t in self.teacher_by_id:
                    req |= set(self.teacher_by_id[t].required_equipment)
        return req

    def item_department(self, item: WorkloadItem) -> str:
        discipline = self.discipline_by_id.get(item.discipline_id)
        return item.department or (discipline.department if discipline else "")

    def eligible_rooms(self, items: list[WorkloadItem]) -> list[Room]:
        """Аудитории, в которые можно поставить занятие (без учёта занятости слота).

        Тип — если указан у элемента (для дистанта с бронью тип может быть пуст: подойдёт
        любая аудитория), вместимость ≥ нужного числа мест (если учитывается), всё оборудование.
        """
        if not any(it.needs_room for it in items):
            return []
        required = {it.required_room_id for it in items if it.required_room_id}
        forbid_pc = any(it.pc_policy == "forbid" for it in items)
        need = self.room_need(items)
        req = self.required_equipment(items)
        return [
            r
            for r in self.active_rooms
            if all(it.accepts_type(r.type_id) for it in items)
            and (not required or required == {r.id})
            and (not forbid_pc or not r.has_pc)
            and self.fits(r, need)
            and req <= set(r.equipment)
        ]

    def room_free(self, room: Room, sid: str, late_ok: bool = False) -> bool:
        """Аудиторию можно занять в слоте: не занята «не нами» и площадка ещё открыта.

        ``late_ok`` — занятие «можно закончить раньше»: ему достаточно начать до закрытия.
        """
        return sid not in self._blocked_sets[room.id] and not self.room_closed(room, sid, late_ok)

    def room_closed(self, room: Room, sid: str, late_ok: bool = False) -> bool:
        """Площадка аудитории закрыта к концу (или, для ``late_ok``, к началу) пары."""
        if room.closes_min is None:
            return False
        s = self.grid.slot_by_id[sid]
        return s.start_min >= room.closes_min if late_ok else s.end_min > room.closes_min

    @staticmethod
    def late_ok(items: list[WorkloadItem]) -> bool:
        return bool(items) and all(it.may_end_early for it in items)

    @cached_property
    def _blocked_sets(self) -> dict[str, set[str]]:
        return {r.id: set(r.blocked) for r in self.rooms}

    def stream_key(self, item: WorkloadItem) -> tuple[object, ...] | None:
        """Ключ «можно поставить потоком»: одна дисциплина, один курс, те же преподаватели, те же
        часы и схема. Элементы с одинаковым ключом и разными группами — кандидаты на поток
        (кафедра кино: 2КП1 + 2КП2 одной парой). None — элемент в потоки не годится."""
        if item.id in self.block_of_item or item.id in self.merge_of_item or item.subgroup_ids:
            return None
        if len(item.group_ids) != 1 or item.group_ids[0] not in self.group_by_id:
            return None
        course = self.group_by_id[item.group_ids[0]].course
        return (
            item.discipline_id,
            course,
            tuple(sorted(item.teacher_ids)),
            item.pairs_per_cycle,
            item.week_pattern,
            item.format,
            item.teacher_in_room,
            item.kind,
            item.room_type_id,
            tuple(sorted(item.required_equipment)),
            item.required_room_id,
            item.pc_policy,
            item.pavilion,
            self.item_department(item),
        )

    def stream_candidates(self) -> list[list[WorkloadItem]]:
        """Наборы элементов (≥ 2 групп), которые можно объединять в поток."""
        by_key: dict[tuple[object, ...], list[WorkloadItem]] = {}
        for it in self.items:
            key = self.stream_key(it)
            if key is not None:
                by_key.setdefault(key, []).append(it)
        return [its for its in by_key.values() if len({it.group_ids[0] for it in its}) >= 2]

    def teacher_on_site(self, item: WorkloadItem) -> bool:
        """Преподаватель физически на площадке (очное занятие или дистант из аудитории)."""
        return item.needs_room

    def occupancy(self, item: WorkloadItem) -> tuple[list[str], list[str]]:
        """Кого занимает занятие: (группы целиком, подгруппы).

        Для элемента синхронного блока — группы блока целиком.
        """
        block = self.block_of_item.get(item.id)
        if block is not None:
            return list(block.group_ids), []
        return list(item.group_ids), list(item.subgroup_ids)

    def item_groups(self, item: WorkloadItem) -> set[str]:
        """Все группы, чьи студенты участвуют (с учётом подгрупп)."""
        whole, subs = self.occupancy(item)
        return set(whole) | {self.subgroup_by_id[s].group_id for s in subs}

    def group_pref(self, group_id: str, sid: str) -> int:
        g = self.group_by_id[group_id]
        if sid in g.prefs_override:
            return g.prefs_override[sid]
        course = self.course_by_num.get(g.course)
        return course.prefs.get(sid, 0) if course else 0

    def teacher_pref(self, teacher_id: str, sid: str, week: Week = Week.BOTH) -> int:
        teacher = self.teacher_by_id[teacher_id]
        common = teacher.prefs.get(sid, 0)
        if week is Week.BOTH:
            return common
        overrides = teacher.odd_prefs if week is Week.ODD else teacher.even_prefs
        return overrides.get(sid, common)

    def group_cells(self, group_id: str) -> list[tuple[str, ...]]:
        """«Клетки» студентов группы: декартово произведение делений на подгруппы.

        Две вещи конфликтуют, если затрагивают общую клетку. Группа без подгрупп —
        одна пустая клетка.
        """
        parts: dict[str, list[str]] = {}
        for s in self.subgroups:
            if s.group_id == group_id:
                parts.setdefault(s.partition, []).append(s.id)
        if not parts:
            return [()]
        return [tuple(c) for c in product(*(sorted(v) for _, v in sorted(parts.items())))]

    def teacher_consecutive_limit(self, teacher_id: str) -> tuple[int | None, bool]:
        t = self.teacher_by_id[teacher_id]
        if t.consecutive_mode == "inherit":
            return self.policy.teacher_max_consecutive, self.policy.teacher_max_consecutive_hard
        if t.consecutive_mode == "off":
            return None, False
        return t.max_consecutive, t.consecutive_mode == "hard"

    def teacher_minimum(self, teacher_id: str) -> tuple[int | None, bool]:
        t = self.teacher_by_id[teacher_id]
        if t.minimum_mode == "inherit":
            return self.policy.teacher_min_per_day, self.policy.teacher_min_per_day_hard
        if t.minimum_mode == "off":
            return None, False
        return t.onsite_minimum, t.minimum_mode == "hard"

    def teacher_limit(self, teacher_id: str, day: int) -> tuple[int | None, bool]:
        t = self.teacher_by_id[teacher_id]
        if day in t.weekday_limits:
            rule = t.weekday_limits[day]
            return rule.maximum, rule.hard
        if t.max_per_day is not None:
            return t.max_per_day, t.max_per_day_hard
        return self.policy.teacher_max_per_day, self.policy.teacher_max_per_day_hard

    def is_heavy(self, item: WorkloadItem) -> bool:
        return self.discipline_by_id[item.discipline_id].difficulty >= self.policy.heavy_threshold

    def teaching_weeks(self, item: WorkloadItem) -> int | None:
        block = self.block_of_item.get(item.id)
        return block.teaching_weeks if block and block.teaching_weeks is not None else item.teaching_weeks

    def week_parity(self, number: int) -> Week:
        first = self.semester.first_week
        return first if number % 2 else (Week.EVEN if first is Week.ODD else Week.ODD)

    def active_in_week(self, item: WorkloadItem, number: int) -> bool:
        duration = self.teaching_weeks(item)
        end = self.semester.final_week
        return number >= 1 and (end is None or number <= end) and (duration is None or number <= duration)

    def visit_periods(self, teacher: Teacher) -> list[tuple[int, set[str]]]:
        """Одна неделя каждой чётности при каждом изменении нагрузки на площадке."""
        if teacher.min_visit_days is None and teacher.max_visit_days is None:
            return []
        items = {it.id for it in self.items if it.needs_room and teacher.id in it.teacher_ids}
        periods = []
        for number in sorted({1, 2, *self.later_week_samples(items)}):
            active = {i for i in items if self.active_in_week(self.item_by_id[i], number)}
            if active:
                periods.append((number, active))
        return periods

    def period_minima(self) -> list[tuple[str, str, int, set[str]]]:
        """Минимумы, которые нужно повторно проверить после окончания коротких дисциплин."""
        if not any(self.teaching_weeks(it) is not None for it in self.items):
            return []
        rules = []
        for t in self.teachers:
            minimum, hard = self.teacher_minimum(t.id)
            if hard and TeacherLimits(self, t.id).scoped(MIN_DAY):
                continue
            # Сохраняем прежнюю оценку для снимков с общим мягким минимумом.
            if minimum and minimum > 1 and (hard or t.minimum_mode == "soft"):
                items = {it.id for it in self.items if it.needs_room and t.id in it.teacher_ids}
                rules.append(("teacher", t.id, minimum, items))
        for g in self.groups:
            course = self.course_by_num.get(g.course)
            if course and course.limits.min_per_day_hard and (course.limits.min_per_day or 0) > 1:
                items = {it.id for it in self.items if g.id in self.item_groups(it)}
                rules.append(("course", g.id, course.limits.min_per_day or 0, items))
        return rules

    def later_week_samples(self, items: set[str]) -> list[int]:
        ends = {n for i in items if (n := self.teaching_weeks(self.item_by_id[i])) is not None}
        return sorted({n + offset for n in ends for offset in (1, 2)})

    def period_allows(
        self, teacher: str, sid: str, duration: int | None, week: Week, *, preferred: bool = False
    ) -> bool:
        t = self.teacher_by_id[teacher]
        boundary = (t.prefer_free_from_week if preferred else t.free_from_week).get(sid)
        if boundary is None:
            return True
        first_affected = boundary + int(week is not Week.BOTH and self.week_parity(boundary) is not week)
        end = self.semester.final_week
        return (end is not None and end < first_affected) or (duration is not None and duration < first_affected)

    def teacher_available(self, teacher_id: str, sid: str, fmt: Format, week: Week) -> bool:
        value = self.teacher_pref(teacher_id, sid, week)
        return value > PREF_FORBIDDEN or (value == PREF_ONLINE_ONLY and fmt is Format.ONLINE)

    def teachers_allow(self, item: WorkloadItem, sid: str, week: Week) -> bool:
        block = self.block_of_item.get(item.id)
        members = [self.item_by_id[i] for i in block.item_ids] if block else [item]
        return all(
            self.teacher_available(t, sid, Format.ONLINE if it.allow_online else it.format, k)
            and self.period_allows(t, sid, self.teaching_weeks(it), k)
            for k in weeks_of(week)
            for it in members
            for t in it.teacher_ids
        )

    def allowed_slots(self, item: WorkloadItem) -> list[Slot]:
        """Слоты, допустимые по формату, доступности участников и аудиторий."""
        groups = self.item_groups(item)
        block = self.block_of_item.get(item.id)
        room_items = [self.item_by_id[i] for i in block.item_ids] if block is not None else [item]
        eligible = [
            (it.may_end_early, self.eligible_rooms([it])) for it in room_items if it.needs_room and not it.allow_online
        ]
        out = []
        for s in self.slots:
            if item.pavilion and s.day != PAVILION_DAY:
                continue
            if not any(self.teachers_allow(item, s.id, k) for k in CYCLE_WEEKS):
                continue
            if any(self.group_pref(g, s.id) <= PREF_FORBIDDEN for g in groups):
                continue
            # нужна хотя бы одна подходящая аудитория, свободная в этом слоте
            if any(rs and not any(self.room_free(r, s.id, late) for r in rs) for late, rs in eligible):
                continue
            out.append(s)
        return out


# ---------------------------------------------------------------- результат


@dataclass
class Assignment:
    """Одно вхождение занятия в расписание."""

    item_id: str
    week: Week
    slot_id: str
    room_id: str | None = None  # None для онлайн
    #: Пометка диспетчера «преподаватель удалённо» (форс-мажор, только для отображения).
    teacher_remote: bool = False
    online_fallback: bool = False


@dataclass
class Schedule:
    assignments: list[Assignment]
    #: Параметры запуска, seed, разбивка штрафа и т. п. — для воспроизводимости.
    meta: dict[str, object] = field(default_factory=dict)

    def by_item(self) -> dict[str, list[Assignment]]:
        out: dict[str, list[Assignment]] = {}
        for a in self.assignments:
            out.setdefault(a.item_id, []).append(a)
        return out
