"""Схемы запросов и ответов API (pydantic через django-ninja). Поля и описания — по-русски."""

import datetime as dt
from typing import Annotated, Any, Literal

from ninja import Field, Schema
from pydantic import field_validator

from scheduler.constraints import FIRST_LATER_WEEK, VISIT_FLOOR, VISIT_MINIMUM
from scheduler.criteria import ROOM_STAGE_CRITS
from scheduler.criteria import Crit as Criterion
from scheduler.departures import Departure
from scheduler.gaps import ReviewedGap
from scheduler.teacher_limits import MAX_GAP_MINUTES, MAX_GAPS_PER_DAY, MAX_GAPS_PER_WEEK

WeekIn = Literal["both", "odd", "even"]


class Error(Schema):
    detail: str


class Ref(Schema):
    id: int
    name: str


class Me(Schema):
    email: str
    name: str
    version: str
    permissions: list[str]


# ------------------------------------------------------------------ семестры


class SemesterOut(Schema):
    id: int
    name: str
    start_date: dt.date
    end_date: dt.date | None
    status: str
    days: list[int]
    pairs: list[int]
    active_run_id: int | None
    approved_variant_id: int | None


class PrecheckOut(Schema):
    diagnosis: str = ""
    ok: bool = Field(description="ошибок нет (решение не исключено)")
    build_error: str = ""
    errors: list[str]
    warnings: list[str]
    hints: list[str]
    stats: dict[str, int]


class TeacherOut(Schema):
    id: int
    name: str
    active: bool
    items: int = Field(description="элементов нагрузки в семестре")
    has_prefs: bool = Field(description="сетка пожеланий на семестр заполнена")


class PrefsOut(Schema):
    teacher: Ref
    semester_id: int
    odd_prefs: dict[str, int]
    even_prefs: dict[str, int]
    prefs: dict[str, int] = Field(description="«день-пара» → −3 (только онлайн) или −2…+2; нет ключа — «всё равно» (0)")
    days: list[int]
    pairs: list[int]
    submitted_at: dt.datetime | None


class PrefsPatch(Schema):
    week: WeekIn = "both"
    set: dict[str, int] = Field(
        default_factory=dict, description="«день-пара» → −3 (только онлайн) или −2…+2 (−2 — нельзя)"
    )
    reset: list[str] = Field(default_factory=list, description="сброс к общей сетке, для общей сетки — к 0")


class PinOut(Schema):
    id: int
    item_id: int
    week: str
    day: int
    pair: int
    room_id: int | None
    room: str


class ItemOut(Schema):
    id: int
    discipline: str
    kind: str
    format: str
    allow_online: bool = False
    planning: str
    pairs_per_cycle: int
    teachers: list[Ref]
    groups: list[Ref]
    pins: list[PinOut]


class PinIn(Schema):
    item_id: int
    week: WeekIn = "both"
    day: int = Field(ge=1, le=6)
    pair: int = Field(ge=1, le=12)
    room_id: int | None = None


# ------------------------------------------------------------------ запуски расчёта


class VisitAllowanceIn(Schema, extra="forbid"):
    teacher_id: str = Field(pattern=r"^[1-9][0-9]*$")
    from_week: int = Field(ge=FIRST_LATER_WEEK, strict=True, description=VISIT_MINIMUM.scope)
    minimum: int = Field(VISIT_FLOOR, ge=VISIT_FLOOR, le=VISIT_FLOOR, strict=True, description=VISIT_MINIMUM.unit)


class TeacherAllowanceIn(Schema, extra="forbid"):
    rule: Literal[
        "teacher_min_day", "teacher_max_day", "teacher_max_consec", "teacher_min_visits", "teacher_max_visits"
    ]
    teacher_id: str | None = Field(None, pattern=r"^[1-9][0-9]*$")
    all_teachers: bool = Field(False, strict=True, exclude_if=lambda value: not value)
    group_id: str | None = Field(None, pattern=r"^[1-9][0-9]*$", exclude_if=lambda value: value is None)
    course: int | None = Field(None, ge=1, le=6, strict=True, exclude_if=lambda value: value is None)
    exclude_teacher_ids: list[Annotated[str, Field(pattern=r"^[1-9][0-9]*$")]] = Field(
        default_factory=list, exclude_if=lambda value: not value
    )
    department: str | None = Field(None, max_length=150, pattern=r"\S")
    day: int | None = Field(None, ge=1, le=6, strict=True)
    parity: WeekIn = "both"
    from_week: int = Field(1, ge=1, strict=True)
    to_week: int | None = Field(None, ge=1, strict=True)
    deviation: int = Field(1, ge=1, le=2, strict=True)


class GapDraftIn(Schema, extra="forbid"):
    rule: Literal["teacher_gap_draft", "teacher_gap_extension"]
    teacher_id: str = Field(pattern=r"^[1-9][0-9]*$")
    minutes: int = Field(ge=1, le=MAX_GAP_MINUTES, strict=True)
    per_day: int = Field(ge=1, le=MAX_GAPS_PER_DAY, strict=True)
    per_week: int = Field(ge=1, le=MAX_GAPS_PER_WEEK, strict=True)
    parity: WeekIn = "both"
    from_week: int = Field(1, ge=1, strict=True)
    to_week: int | None = Field(None, ge=1, strict=True)
    day: None = None
    department: None = None
    deviation: Literal[1] = 1


class WeightedIn(Schema, extra="forbid"):
    mode: Literal["weighted"]


class LexIn(Schema, extra="forbid"):
    mode: Literal["lex"]
    lex_levels: list[list[Criterion]] | None = None

    @field_validator("lex_levels")
    @classmethod
    def validate_levels(cls, levels: list[list[Criterion]] | None) -> list[list[Criterion]] | None:
        if levels is None:
            return None
        if not levels or not all(levels):
            raise ValueError("Укажите хотя бы один уровень и критерий в каждом уровне")
        seen: set[Criterion] = set()
        for level in levels:
            for criterion in level:
                if criterion in ROOM_STAGE_CRITS:
                    raise ValueError(f"{criterion} применяется только при назначении аудиторий")
                if criterion in seen:
                    raise ValueError(f"Критерий {criterion} указан повторно")
                seen.add(criterion)
        return levels


class RunIn(Schema, extra="forbid"):
    optimization: Annotated[WeightedIn | LexIn, Field(discriminator="mode")] | None = None
    weight_overrides: dict[Criterion, Annotated[int, Field(strict=True, ge=0, le=10000)]] = Field(
        default_factory=dict,
        description="Ручные веса поверх профиля. Карта заменяется целиком, {} снимает все настройки.",
    )
    teacher_allowances: list[TeacherAllowanceIn | GapDraftIn] = Field(default_factory=list, max_length=100)
    visit_allowance: VisitAllowanceIn | None = None
    time_limit_s: int = Field(300, ge=10, le=7200, description="время на один вариант, с")
    variants: int = Field(3, ge=1, le=10)
    preset_id: int | None = Field(None, description="пресет весов; пусто — отмеченный «по умолчанию»")
    reference_variant_id: int | None = Field(None, ge=1, description="пересборка от варианта (минимум изменений)")
    workers: int | None = Field(None, ge=1, description="ядер; не больше SOLVER_MAX_WORKERS")
    seed: int = 0
    min_diff: int = Field(10, ge=0)
    name_prefix: str = Field("Вариант", max_length=80)


class ProfilePreview(Schema):
    name: str
    mode: Literal["weighted", "lex"]
    weights: dict[str, int]
    pref_cost: dict[str, int]
    lex_levels: list[list[str]]


class ScopeGroup(Schema):
    id: str
    name: str
    course: int


class ScopePreview(Schema):
    groups: list[ScopeGroup]
    eligible_teacher_ids: list[list[str]]
    first_parity: WeekIn
    final_week: int | None
    pin_count: int
    reference_name: str | None


class RunPreview(Schema):
    scope: ScopePreview | None
    effective: RunIn
    requested_workers: int | None
    supplied: list[str]
    profile: ProfilePreview
    builtin: ProfilePreview
    base_mode: Literal["weighted", "lex"]
    base_levels: list[list[str]]
    effective_levels: list[list[str]]
    slot_criteria: list[str]
    base_weights: dict[str, int]
    preset_weights: list[str]
    preset_costs: list[str]
    preset_levels: bool
    labels: dict[str, str]


class VisitDeparture(Schema):
    teacher_id: str
    week: int
    day: int
    slots: list[str]
    baseline: int
    actual: int


class TeacherDeparture(VisitDeparture):
    rule: str
    day: int | None


class RunOut(Schema):
    diagnosis: dict[str, Any]
    teacher_allowances: list[TeacherAllowanceIn | GapDraftIn]
    scenario_id: int | None
    scenario_revision: int | None
    solver_version: str
    variant_scores: dict[str, int | None]
    seed: int
    min_diff: int
    name_prefix: str
    visit_allowance: VisitAllowanceIn | None
    departures: dict[str, list[TeacherDeparture | VisitDeparture]]
    id: int
    semester_id: int
    status: str = Field(description="queued | running | done | failed | cancelled")
    status_label: str
    created_at: dt.datetime
    started_at: dt.datetime | None
    finished_at: dt.datetime | None
    elapsed_s: float | None
    time_limit_s: float
    variants_requested: int
    workers: int
    preset_id: int | None
    reference_variant_id: int | None
    cancel_requested: bool
    progress: dict[str, Any] = Field(description="variant, of, stage, elapsed_s, objective, bound, gap")
    message: str
    solver_status: str
    variant_ids: list[int]
    log: str | None = None


class Conflict(Schema):
    detail: str
    active_run_id: int | None


# ------------------------------------------------------------------ варианты


class VariantOut(Schema):
    id: int
    semester_id: int
    name: str
    status: str = Field(description="draft | approved")
    total: int | None = Field(description="штраф по независимой проверке; меньше — лучше")
    solver_status: str
    created_at: dt.datetime
    wall_time_s: float | None
    run_id: int | None
    changes: int | None = Field(description="при пересборке: занятий сдвинуто по времени относительно эталона")
    room_changes: int | None = Field(description="при пересборке: то же время, но другая аудитория, чем в эталоне")


class Crit(Schema):
    code: str
    label: str
    count: int


class VariantDetail(VariantOut):
    breakdown: list[Crit]
    params: dict[str, Any]
    note: str


class Violation(Schema):
    code: str
    message: str
    slot: str | None = Field(None, description="где: «день-пара»; пусто — не привязано к клетке")
    week: str | None = Field(None, description="odd | even; пусто — обе недели или не важно")
    items: list[int] = Field(default_factory=list, description="элементы нагрузки, из-за которых нарушение")


class Move(Schema):
    item_id: int
    week: WeekIn = "both"
    day: int
    pair: int
    to_day: int
    to_pair: int
    to_room_id: int | None = Field(None, description="пусто — аудитория прежняя")


class CheckIn(Schema):
    moves: list[Move] = Field(default_factory=list, description="перенести занятия и проверить (вариант не меняется)")


class RebuildIn(Schema, extra="forbid"):
    moves: list[Move] = Field(min_length=1, description="переносы из исходного варианта")
    time_limit_s: int = Field(300, ge=10, le=7200)
    variants: int = Field(1, ge=1, le=10)


class CheckOut(Schema):
    departures: list[Departure]
    gaps: list[ReviewedGap]
    ok: bool = Field(description="жёстких нарушений нет")
    hard: list[Violation]
    warnings: list[Violation]
    total: int
    base_total: int = Field(description="штраф варианта без переносов")
    delta: int
    breakdown: list[Crit]


class Entity(Schema):
    id: str
    name: str


class Lesson(Schema):
    item_id: int
    week: str = Field(description="both | odd | even — неделя назначения (для переноса в /check)")


class GridEntry(Schema):
    discipline: str
    teachers: str
    groups: str
    room: str
    marks: list[str]
    lessons: list[Lesson] = Field(description="что стоит в клетке: элементы нагрузки и их недели")
    block_id: str = Field("", description="синхронный блок (английский по подгруппам); пусто — не блок")
    block: str = Field("", description="название блока")


class GridRow(Schema):
    pair: int
    time: str
    cells: list[list[GridEntry]] = Field(description="по дням недели (см. days)")


class GridOut(Schema):
    by: str
    key: str
    name: str
    week: str
    days: list[str]
    rows: list[GridRow]


class FreeRoomOut(Schema):
    room_id: str
    name: str
    capacity: int
    type_name: str
    equipment: str
    free_pairs: list[int]
    fully_free: bool


class PlacementOut(Schema):
    week: str
    day: int
    pair: int
    room: str
    label: str


class ChangeOut(Schema):
    item_id: str
    discipline: str
    groups: list[str]
    teachers: list[str]
    kind: str = Field(description="перенос | аудитория | добавлено | убрано")
    before: list[PlacementOut]
    after: list[PlacementOut]


class DiffOut(Schema):
    variant_id: int
    against_variant_id: int
    moved: int = Field(description="занятий (по неделям цикла) в другое время")
    room_changed: int
    affected_groups: list[str]
    affected_teachers: list[str]
    affected_rooms: list[str]
    changes: list[ChangeOut]


class ScenarioChange(Schema, extra="forbid"):
    name: str | None = Field(None, max_length=100, pattern=r"\S")
    options: RunIn = Field(default_factory=RunIn)


class ProposalRef(Schema, extra="forbid"):
    run_id: int = Field(ge=1, strict=True)
    index: int = Field(ge=0, strict=True)


class ScenarioCreate(ScenarioChange):
    proposal: ProposalRef | None = None
    name: str = Field(max_length=100, pattern=r"\S")
    parent_id: int | None = Field(None, ge=1)


class ScenarioOut(Schema):
    id: int
    semester_id: int
    name: str
    parent_id: int | None
    revision: int
    options: RunIn
    source_changed: bool


class ScenarioHistory(ScenarioOut):
    runs: list[RunOut]
    changed_run_ids: list[int]


class RoomRuleIn(Schema, extra="forbid"):
    pavilion: bool = Field(default=False, strict=True)
    required_room_id: Annotated[int, Field(strict=True, ge=1)] | None
    pc_policy: Literal["any", "forbid", "prefer_without"]
    department: str = Field(max_length=100)


class RoomRuleOut(RoomRuleIn):
    id: int
    discipline: str
    groups: list[str]
    inherited_department: str


class RoomChoice(Ref):
    active: bool
    has_pc: bool


class RoomRules(Schema):
    items: list[RoomRuleOut]
    rooms: list[RoomChoice]
