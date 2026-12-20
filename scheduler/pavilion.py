"""Выделенный день группы. Закрепления и готовое расписание проверяются одинаково."""

from collections import defaultdict
from collections.abc import Iterable, Iterator

from .domain import PAVILION_DAY, Assignment, Pin, Problem, Week, weeks_of


def conflicts(p: Problem, rows: Iterable[Pin | Assignment]) -> Iterator[tuple[str, str, str, Week, tuple[str, ...]]]:
    if not any(it.pavilion for it in p.items):
        return
    by_group: dict[tuple[str, Week], list[Pin | Assignment]] = defaultdict(list)
    for row in rows:
        item = p.item_by_id.get(row.item_id)
        slot = p.grid.slot_by_id.get(row.slot_id)
        if not item or not slot:
            continue
        if slot.day != PAVILION_DAY:
            if item.pavilion:
                yield "pavilion_weekday", "Занятие в павильоне возможно только в среду", slot.id, row.week, (item.id,)
            continue
        for week in weeks_of(row.week):
            # Все курсы начинаются с первой недели. Достаточно проверить первое
            # появление каждой чётности, далее состав активных курсов только убывает.
            number = 1 if week == p.week_parity(1) else 2
            if p.active_in_week(item, number):
                for group in sorted(p.item_groups(item)):
                    by_group[group, week].append(row)
    for (group, week), entries in by_group.items():
        anchor = next((r for r in entries if p.item_by_id[r.item_id].pavilion), None)
        if anchor is None:
            continue
        for other in entries:
            if other is anchor:
                continue
            if other.slot_id == anchor.slot_id and p.item_by_id[other.item_id].pavilion:
                block = p.block_of_item.get(anchor.item_id)
                merge = p.merge_of_item.get(anchor.item_id)
                if block and other.item_id in block.item_ids:
                    continue
                if merge and other.item_id in merge.item_ids and anchor.room_id == other.room_id:
                    continue
            message = f"Группа {p.group_by_id[group].name}: в день павильона другие пары запрещены"
            yield "pavilion_day", message, other.slot_id, week, (anchor.item_id, other.item_id)
