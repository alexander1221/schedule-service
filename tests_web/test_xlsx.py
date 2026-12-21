"""Импорт/экспорт xlsx: обратимость, ошибки по строкам, «всё или ничего», пробный прогон."""

import io

import pytest
from openpyxl import load_workbook

from timetable import models as m
from timetable.services.problem import build_problem
from timetable.xlsx.references import export_references, import_references
from timetable.xlsx.workload import COLUMNS, SHEET, export_workload, import_workload

pytestmark = pytest.mark.django_db


def _wb(data: bytes):
    return load_workbook(io.BytesIO(data))


def _save(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _col(ws, key):
    title = COLUMNS[key][0]
    return next(c.column for c in ws[1] if c.value == title)


def test_teacher_online_availability_round_trip(synthetic):
    semester = synthetic[0]
    workbook = _wb(export_references(semester))
    grid = workbook["Доступность"]
    grid.cell(2, 3).value = "онлайн"
    result = import_references(semester, _save(workbook), dry_run=False)
    assert result.ok, result.errors
    output = _wb(export_references(semester))
    assert output["Доступность"].cell(2, 3).value == "онлайн"


def test_parity_overrides_round_trip_and_old_sheet_preserves_exceptions(synthetic):
    sem = synthetic[0]
    wb = _wb(export_references(sem))
    sheet = wb["Доступность"]
    cols = {cell.value: cell.column for cell in sheet[1]}
    odd, even = cols["Нечётная Пн 1"], cols["Чётная Пн 1"]
    sheet.cell(2, 3).value = -2
    sheet.cell(2, odd).value = 0
    sheet.cell(2, even).value = "онлайн"
    assert import_references(sem, _save(wb), dry_run=False).ok
    sheet.delete_cols(odd, (even - odd) * 2)
    assert import_references(sem, _save(wb), dry_run=False).ok
    wb = _wb(export_references(sem))
    sheet = wb["Доступность"]
    assert sheet.cell(2, odd).value == 0
    assert sheet.cell(2, even).value == "онлайн"
    sheet.cell(2, odd).value = None
    assert import_references(sem, _save(wb), dry_run=False).ok
    assert _wb(export_references(sem))["Доступность"].cell(2, odd).value is None


def test_workload_export_import_is_noop(synthetic):
    sem = synthetic[0]
    data = export_workload(sem)
    rep = import_workload(sem, data, dry_run=False)
    assert rep.ok, [str(e) for e in rep.errors]
    assert rep.applied
    assert rep.created == {} and rep.updated == {}  # ничего не изменилось


def test_periods_round_trip_and_old_workbook_preserves_them(synthetic):
    sem = synthetic[0]
    wb = _wb(export_workload(sem))
    workload, blocks = wb[SHEET], wb["Блоки"]
    item = sem.items.get(pk=workload.cell(2, _col(workload, "id")).value)
    block = sem.blocks.get(name=blocks.cell(2, 1).value)
    workload.cell(2, _col(workload, "teaching_weeks")).value = 6
    blocks.cell(2, 3).value = 8
    for legacy in (False, True):
        if legacy:
            workload.delete_cols(_col(workload, "teaching_weeks"))
            blocks.delete_cols(3)
        report = import_workload(sem, _save(wb), dry_run=False)
        assert report.ok, report.errors
        item.refresh_from_db()
        block.refresh_from_db()
        assert (item.teaching_weeks, block.teaching_weeks) == (6, 8)
    exported = _wb(export_workload(sem))
    assert exported[SHEET].cell(2, _col(exported[SHEET], "teaching_weeks")).value == 6
    assert exported["Блоки"].cell(2, 3).value == 8


def test_workload_update_and_create(synthetic):
    sem = synthetic[0]
    wb = _wb(export_workload(sem))
    ws = wb[SHEET]
    first_id = ws.cell(row=2, column=_col(ws, "id")).value
    ws.cell(row=2, column=_col(ws, "pairs")).value = 5
    # новая строка: копия второй без ID
    new_row = [c.value for c in ws[3]]
    new_row[_col(ws, "id") - 1] = None
    new_row[_col(ws, "comment") - 1] = "новая"
    ws.append(new_row)
    before = m.WorkloadItem.objects.filter(semester=sem).count()
    rep = import_workload(sem, _save(wb), dry_run=False)
    assert rep.ok, [str(e) for e in rep.errors]
    assert rep.updated == {"элементы нагрузки": 1}
    assert rep.created.get("элементы нагрузки") == 1
    assert m.WorkloadItem.objects.get(pk=first_id).pairs_per_cycle == 5
    assert m.WorkloadItem.objects.filter(semester=sem).count() == before + 1


def test_dry_run_writes_nothing(synthetic):
    sem = synthetic[0]
    wb = _wb(export_workload(sem))
    ws = wb[SHEET]
    item_id = ws.cell(row=2, column=_col(ws, "id")).value
    old = m.WorkloadItem.objects.get(pk=item_id).pairs_per_cycle
    ws.cell(row=2, column=_col(ws, "pairs")).value = old + 1
    rep = import_workload(sem, _save(wb), dry_run=True)
    assert rep.ok and not rep.applied and rep.updated
    assert m.WorkloadItem.objects.get(pk=item_id).pairs_per_cycle == old


def test_errors_are_per_row_and_nothing_is_applied(synthetic):
    sem = synthetic[0]
    wb = _wb(export_workload(sem))
    ws = wb[SHEET]
    item_id = ws.cell(row=2, column=_col(ws, "id")).value
    ws.cell(row=2, column=_col(ws, "pairs")).value = 6  # корректная правка...
    first_teacher = ws.cell(row=3, column=_col(ws, "teachers")).value.split(";")[0]
    ws.cell(row=3, column=_col(ws, "teachers")).value = first_teacher[:-1] + "ъ"  # ...и опечатка
    ws.cell(row=4, column=_col(ws, "kind")).value = "семинарище"
    ws.cell(row=5, column=_col(ws, "pairs")).value = "три"
    old = m.WorkloadItem.objects.get(pk=item_id).pairs_per_cycle
    rep = import_workload(sem, _save(wb), dry_run=False)
    assert not rep.ok and not rep.applied
    rows = {(e.row, e.column) for e in rep.errors}
    assert (3, "Преподаватели") in rows and (4, "Вид") in rows and (5, "Пар за 2 недели") in rows
    assert any("Возможно" in e.message for e in rep.errors if e.row == 3)
    assert m.WorkloadItem.objects.get(pk=item_id).pairs_per_cycle == old  # всё или ничего


def test_column_order_free_and_required_columns(synthetic):
    sem = synthetic[0]
    wb = _wb(export_workload(sem))
    ws = wb[SHEET]
    ws.move_range("A1:A500", cols=20)  # перенесли ID в конец
    rep = import_workload(sem, _save(wb), dry_run=True)
    assert rep.ok, [str(e) for e in rep.errors]
    ws.delete_cols(_col(ws, "discipline"))
    rep = import_workload(sem, _save(wb), dry_run=True)
    assert not rep.ok and "Дисциплина" in rep.errors[0].message


def test_replace_mode_deletes_missing(synthetic):
    sem = synthetic[0]
    wb = _wb(export_workload(sem))
    ws = wb[SHEET]
    ws.delete_rows(2, 3)
    before = m.WorkloadItem.objects.filter(semester=sem).count()
    rep = import_workload(sem, _save(wb), dry_run=False, replace=True)
    assert rep.ok
    assert rep.deleted == {"элементы нагрузки": 3}
    assert m.WorkloadItem.objects.filter(semester=sem).count() == before - 3


def test_in_person_without_room_type_is_rejected(synthetic):
    sem = synthetic[0]
    wb = _wb(export_workload(sem))
    ws = wb[SHEET]
    for r in range(2, ws.max_row + 1):
        if ws.cell(row=r, column=_col(ws, "format")).value == "очно":
            ws.cell(row=r, column=_col(ws, "room_type")).value = None
            row = r
            break
    rep = import_workload(sem, _save(wb), dry_run=True)
    assert any(e.row == row and "тип аудитории" in e.message for e in rep.errors)


def test_not_xlsx_file(synthetic):
    rep = import_workload(synthetic[0], b"this is not excel", dry_run=True)
    assert not rep.ok and "xlsx" in rep.errors[0].message


def test_references_roundtrip_and_upsert(synthetic):
    sem = synthetic[0]
    data = export_references(sem)
    rep = import_references(sem, data, dry_run=False)
    assert rep.ok, [str(e) for e in rep.errors]
    assert rep.created == {} and rep.updated == {}
    wb = _wb(data)
    wb["Преподаватели"].append(["Новикова Н.Н.", "novikova@college.example", "да", 4, "нет"])
    wb["Аудитории"].append(["999", "Корпус 3", 40, "Обычная", "да"])
    ws = wb["Доступность"]
    ws.cell(row=2, column=3).value = -2  # Пн 1 у первого преподавателя
    rep = import_references(sem, _save(wb), dry_run=False)
    assert rep.ok, [str(e) for e in rep.errors]
    assert rep.created["преподаватели"] == 1 and rep.created["аудитории"] == 1
    t = m.Teacher.objects.get(name=ws.cell(row=2, column=1).value)
    assert m.TeacherAvailability.objects.get(teacher=t, semester=sem).prefs["1-1"] == -2


def test_references_bad_values(synthetic):
    sem = synthetic[0]
    wb = _wb(export_references(sem))
    wb["Аудитории"].append(["998", "", "много", "Несуществующий", "да"])
    wb["Доступность"].cell(row=2, column=3).value = 5
    rep = import_references(sem, _save(wb), dry_run=False)
    assert not rep.ok
    assert not m.Room.objects.filter(name="998").exists()
    assert {e.sheet for e in rep.errors} == {"Аудитории", "Доступность"}


def test_online_permission_round_trip_and_actual_format_in_saved_schedule():
    from scheduler.domain import Week
    from scheduler.solver import SolveParams
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem
    from timetable.services.variants import load_variant, run_and_save
    from timetable.services.views import grid

    p = tiny(days=[1, 2, 3, 4, 5], rooms=1)
    p.teachers[0].prefs = {s.id: -2 for s in p.slots}
    p.teachers[0].prefs.update({"2-2": 0, "4-2": -3})
    add_item(p, "flex", n=4)
    sem, ids = import_problem(p, "Проверка формата")
    wb = _wb(export_workload(sem))
    ws = wb[SHEET]
    ws.cell(2, _col(ws, "allow_online")).value = "да"
    report = import_workload(sem, _save(wb), dry_run=False)
    assert report.ok, report.errors
    assert sem.items.get().allow_online
    exported = _wb(export_workload(sem))[SHEET]
    assert exported.cell(2, _col(exported, "allow_online")).value == "да"
    ws.delete_cols(_col(ws, "allow_online"))
    assert import_workload(sem, _save(wb), dry_run=False).ok
    assert sem.items.get().allow_online
    result, saved = run_and_save(sem, SolveParams(time_limit_s=3, workers=1))
    assert saved, result.diagnostics
    problem, schedule = load_variant(saved[0])
    rows = grid(problem, schedule, "teacher", str(ids.teachers["t1"]), Week.ODD)
    assert rows[1].cells[1][0].room
    assert rows[1].cells[3][0].room == ""
    assert "онлайн (вместо очного)" in rows[1].cells[3][0].marks


def test_personal_minimum_xlsx_and_old_columns(synthetic):
    sem = synthetic[0]
    wb = _wb(export_references(sem))
    ws = wb["Доступность"]
    t = m.Teacher.objects.get(name=ws.cell(2, 1).value)
    col = ws.max_column
    ws.cell(2, col - 1).value = "Обязательно"
    ws.cell(2, col).value = 3
    assert import_references(sem, _save(wb), dry_run=False).ok
    exported = _wb(export_references(sem))["Доступность"]
    assert exported.cell(2, col - 1).value == "Обязательно"
    assert exported.cell(2, col).value == 3
    ws.cell(2, col).value = None
    assert not import_references(sem, _save(wb), dry_run=False).ok
    ws.delete_cols(col - 1, 2)
    assert import_references(sem, _save(wb), dry_run=False).ok
    av = sem.availability.get(teacher=t)
    assert (av.minimum_mode, av.onsite_minimum) == ("hard", 3)
    problem = build_problem(sem)
    assert problem.teacher_minimum(str(t.pk)) == (3, True)


def test_weekday_limits_roundtrip_validation_and_legacy_import(synthetic):
    sem = synthetic[0]
    wb = _wb(export_references(sem))
    ws = wb["Доступность"]
    cols = {cell.value: cell.column for cell in ws[1]}
    t = m.Teacher.objects.get(name=ws.cell(2, 1).value)
    mode = cols["Ср режим максимума"]
    maximum = cols["Ср максимум"]
    ws.cell(2, mode).value = "Обязательно"
    ws.cell(2, maximum).value = 4
    ws.cell(2, cols["Чт режим максимума"]).value = "Отключено"
    assert import_references(sem, _save(wb), dry_run=False).ok
    problem = build_problem(sem)
    assert problem.teacher_limit(str(t.pk), 3) == (4, True)
    assert problem.teacher_limit(str(t.pk), 4) == (None, False)
    out = _wb(export_references(sem))["Доступность"]
    assert out.cell(2, maximum).value == 4 and out.cell(2, mode).value == "Обязательно"
    ws.cell(2, maximum).value = -1
    assert not import_references(sem, _save(wb), dry_run=False).ok
    ws.delete_cols(mode, 2)
    assert import_references(sem, _save(wb), dry_run=False).ok
    assert build_problem(sem).teacher_limit(str(t.pk), 3) == (4, True)


def test_consecutive_limit_roundtrip_and_old_workbook(synthetic):
    sem = synthetic[0]
    wb = _wb(export_references(sem))
    ws = wb["Доступность"]
    cols = {cell.value: cell.column for cell in ws[1]}
    t = m.Teacher.objects.get(name=ws.cell(2, 1).value)
    mode, limit = cols["Режим пар подряд"], cols["Максимум подряд"]
    ws.cell(2, mode).value = "Желательно"
    ws.cell(2, limit).value = 3
    assert import_references(sem, _save(wb), dry_run=False).ok
    out = _wb(export_references(sem))["Доступность"]
    assert out.cell(2, mode).value == "Желательно" and out.cell(2, limit).value == 3
    ws.cell(2, limit).value = 0
    assert not import_references(sem, _save(wb), dry_run=False).ok
    ws.delete_cols(mode, 2)
    assert import_references(sem, _save(wb), dry_run=False).ok
    assert build_problem(sem).teacher_consecutive_limit(str(t.pk)) == (3, False)


def test_visit_days_roundtrip_partial_import_and_validation(synthetic):
    sem = synthetic[0]
    wb = _wb(export_references(sem))
    ws = wb["Доступность"]
    cols = {cell.value: cell.column for cell in ws[1]}
    t = m.Teacher.objects.get(name=ws.cell(2, 1).value)
    low, high = cols["Минимум дней приезда"], cols["Максимум дней приезда"]
    ws.cell(2, low).value = 2
    ws.cell(2, low + 1).value = "Желательно"
    ws.cell(2, high).value = 3
    ws.cell(2, high + 1).value = "Обязательно"
    assert import_references(sem, _save(wb), dry_run=False).ok
    out = _wb(export_references(sem))["Доступность"]
    assert out.cell(2, low).value == 2 and out.cell(2, high + 1).value == "Обязательно"
    ws.cell(2, low).value = None
    ws.cell(2, low + 1).value = None
    ws.cell(2, high).value = 1
    assert not import_references(sem, _save(wb), dry_run=False).ok
    ws.delete_cols(low, 4)
    assert import_references(sem, _save(wb), dry_run=False).ok
    teacher = build_problem(sem).teacher_by_id[str(t.pk)]
    assert (teacher.min_visit_days, teacher.min_visit_days_hard) == (2, False)
    assert (teacher.max_visit_days, teacher.max_visit_days_hard) == (3, True)


def test_room_rules_round_trip_and_old_sheet():
    from tests.helpers import add_item, tiny
    from timetable.services.problem import import_problem

    p = tiny()
    add_item(p, "x", pavilion=True, department="Кино", pc_policy="prefer_without", required_room_id="r1")
    sem, ids = import_problem(p, "Кабинет")
    wb = _wb(export_workload(sem))
    sheet = wb[SHEET]
    sem.items.update(pavilion=False, department="", pc_policy="any", required_room=None)
    for old in (False, True):
        if old:
            for field in ("pavilion", "department", "pc_policy", "required_room"):
                sheet.delete_cols(_col(sheet, field))
        result = import_workload(sem, _save(wb), dry_run=False)
        assert result.ok, result.errors
        item = sem.items.get()
        assert item.pavilion and build_problem(sem).items[0].pavilion
        assert item.department == "Кино" and item.pc_policy == "prefer_without"
        assert item.required_room_id == ids.rooms["r1"]
    wb = _wb(export_workload(sem))
    sheet = wb[SHEET]
    cell = sheet.cell(2, _col(sheet, "pavilion"))
    for value, expected in [(None, True), ("нет", False)]:
        cell.value = value
        assert import_workload(sem, _save(wb), dry_run=False).ok
        assert sem.items.get().pavilion is expected
