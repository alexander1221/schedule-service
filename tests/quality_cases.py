"""Синтетические задачи #49 для pytest и повторного расчёта через schedule_cli.py."""

from pathlib import Path

from scheduler.domain import Assignment, Pin, Problem, Schedule, Week
from scheduler.serialization import problem_to_dict, save_json, schedule_to_dict

from .helpers import add_item, tiny


def _semester(*, overloaded: bool) -> Problem:
    p = tiny(days=[1, 2], n_groups=2, n_teachers=2)
    course = p.courses[0]
    course.limits.max_per_day = 2
    course.prefs = {s.id: -2 for s in p.slots if s.pair > 3}
    for i in (1, 2):
        add_item(p, f"math{i}", teacher="t1", groups=[f"g{i}"], n=4)
        add_item(p, f"history{i}", teacher="t2", groups=[f"g{i}"], disc="d2", n=4)
        if overloaded:
            # Третья пара сверх пожелания курса у двух групп в оба дня обеих недель.
            add_item(p, f"physics{i}", teacher=f"t{i}", groups=[f"g{i}"], disc="d3", n=4)
    return p


def _one_room(*, second_pair: int) -> Problem:
    p = tiny(n_groups=2, n_teachers=2, rooms=1)
    p.policy.teacher_min_per_day = None
    for i, teacher in enumerate(p.teachers, 1):
        teacher.prefs = {s.id: -2 for s in p.slots if s.pair > 2}
        teacher.prefs["1-2"] = second_pair
        add_item(p, f"lab{i}", teacher=teacher.id, groups=[f"g{i}"])
    return p


def _short_course() -> Problem:
    p = tiny(rooms=1)
    add_item(p, "long")
    add_item(p, "short", disc="d2", teaching_weeks=8)
    teacher = p.teachers[0]
    teacher.prefs = {s.id: -2 for s in p.slots if s.pair > 2}
    teacher.free_from_week = {"1-2": 9}
    teacher.minimum_mode = "soft"
    teacher.onsite_minimum = 2
    return p


def write_cases(directory: Path) -> None:
    """Сохранить входы в штатном формате снимков, включая расписание до переноса."""
    for name, problem in (
        ("regular", _semester(overloaded=False)),
        ("overloaded", _semester(overloaded=True)),
        ("room_shortage", _one_room(second_pair=-1)),
        ("infeasible", _one_room(second_pair=-2)),
        ("short_course", _short_course()),
    ):
        save_json(problem_to_dict(problem), directory / f"{name}.json")

    p = tiny()
    for i in (1, 2, 3):
        add_item(p, f"i{i}", disc=f"d{i}")
    reference = Schedule([Assignment(f"i{i}", Week.BOTH, f"1-{i}", "r2") for i in (1, 2, 3)])
    p.pins = [Pin("i1", Week.BOTH, "1-4")]
    save_json(problem_to_dict(p), directory / "rebuild.json")
    save_json(schedule_to_dict(reference), directory / "reference.json")


if __name__ == "__main__":
    write_cases(Path("output/quality-49"))
