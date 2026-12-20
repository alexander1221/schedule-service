"""Пределы временных отступлений. Допуск действует только внутри одного расчёта."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal


@dataclass(frozen=True)
class Constraint:
    unit: str
    scope: str
    max_deviation: int = 0
    priority: Literal["mandatory", "before_preferences"] = "mandatory"
    requires_consent: bool = False

    def minimum(self, baseline: int, *limits: int) -> int:
        """Нижняя граница при одновременном действии всех переданных пределов."""
        if not limits:
            return baseline
        return max(baseline - self.max_deviation, *limits)


VISIT_MINIMUM = Constraint("пар за день приезда", "преподаватель с заданной недели", 1, "before_preferences")
VISIT_BASELINE = 2
VISIT_FLOOR = VISIT_BASELINE - VISIT_MINIMUM.max_deviation
FIRST_LATER_WEEK = 3  # первые две недели задают повторяющийся цикл

# Белый список для API задаёт RunIn. Регистрация правила сама по себе не открывает его для изменения.
CONSTRAINTS = MappingProxyType(
    {
        "teacher_gap_draft": Constraint("окон", "преподаватель и недели сценария", 1, "before_preferences", True),
        "teacher_gap_extension": Constraint("окон", "преподаватель и недели сценария", 1, "before_preferences", True),
        "teacher_min_day": VISIT_MINIMUM,
        "teacher_max_day": Constraint("пар в день", "преподаватель, день и неделя", 2, "before_preferences"),
        "teacher_max_consec": Constraint("пар подряд", "преподаватель, день и неделя", 2, "before_preferences"),
        "teacher_min_visits": Constraint("дней приезда", "преподаватель и неделя", 1, "before_preferences"),
        "teacher_max_visits": Constraint("дней приезда", "преподаватель и неделя", 2, "before_preferences"),
        "overlap": Constraint("пересечений", "участник или аудитория в слоте"),
        "teacher_forbidden": Constraint("запрещённых пар", "преподаватель, слот и чётность"),
        "format": Constraint("несовместимых пар", "занятие и слот"),
        "equipment": Constraint("несовместимых пар", "занятие и аудитория"),
        "capacity": Constraint("недостающих мест", "занятие и аудитория"),
        "period": Constraint("пар вне периода", "дисциплина или блок"),
        "load": Constraint("пар за цикл", "элемент нагрузки"),
        "synchrony": Constraint("нарушений", "синхронный блок"),
        "pins": Constraint("нарушенных закреплений", "вхождение занятия"),
    }
)
