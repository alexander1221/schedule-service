import pytest

from scheduler.diagnostics import describe, report
from scheduler.domain import Pin, SyncBlock, Week
from scheduler.precheck import precheck
from scheduler.solver import CpSatSolver, SolveParams, SolveResult, Status
from scheduler.teacher_limits import TeacherAllowance

from .helpers import add_item, reset, tiny


def test_eight_blocks_need_twenty_slots():
    p = tiny(days=[1, 2], n_teachers=8)
    for i, t in enumerate(p.teachers):
        t.prefs = {s.id: -2 for s in p.slots[10:]}
        t.even_prefs = {p.slots[9].id: -2}
        item = add_item(p, str(i), teacher=t.id, groups=[], headcount=10, n=3 if i < 4 else 2)
        p.blocks.append(SyncBlock(str(i), f"Блок {i}", ["g1"], [item.id]))
    reset(p)
    result = CpSatSolver().solve(p, SolveParams())
    data = report(result, 10)
    assert data["kind"] == "infeasible"
    (conflict,) = [c for c in data["conflicts"] if c["rule"] == "joint_slot_capacity"]
    assert (conflict["required"], conflict["available"], conflict["deficit"]) == (20, 19, 1)
    assert conflict["weeks"] == [1, 2] and "Г-1" in conflict["participant"]
    witness = conflict["witness"]
    assert len(witness["blocks"]) == 8 and len(witness["slots"]) == 19
    assert "Дефицит слотов — 1" in conflict["message"]
    assert data["proposals"][0]["verification"] == "hypothesis"
    for t in p.teachers:
        t.even_prefs.clear()
    assert not [f for f in precheck(p) if f.level == "error"]


def test_local_minimum_and_personal_ban():
    p = tiny()
    teacher = p.teachers[0]
    teacher.max_per_day, teacher.max_per_day_hard = 1, True
    for i in range(1, 4):
        add_item(p, str(i), disc=f"d{i}")
        p.pins.append(Pin(str(i), Week.BOTH, f"1-{i}"))

    def suggestion():
        return next(f.proposal for f in precheck(p) if f.code == "teacher_max_day")

    assert suggestion()["minimum"] == 2
    assert not p.teacher_allowances
    teacher.forbid_allowances = True
    assert suggestion() is None
    teacher.forbid_allowances = False
    p.teacher_allowances = [TeacherAllowance("teacher_max_day", teacher_id=teacher.id, deviation=1)]
    assert suggestion() is None


@pytest.mark.parametrize(
    "status,kind", [(Status.UNKNOWN, "timeout"), (Status.CANCELLED, "cancelled"), (Status.INFEASIBLE, "infeasible")]
)
def test_outcome_independent_of_cause_search(status, kind):
    result = SolveResult(status, cause_search="limited")
    diagnosis = describe("failed", status.value, report(result, 60))
    assert diagnosis["kind"] == kind
    if status == Status.UNKNOWN:
        assert "невозмож" not in diagnosis["label"].lower()
        assert diagnosis["proposals"][0]["time_limit_s"] == 120
        assert "proposals" not in report(result, 7200)
    elif status == Status.INFEASIBLE:
        assert diagnosis["cause_search"] == "limited"
    else:
        assert "proposals" not in diagnosis


def test_bad_input_and_legacy_results():
    p = tiny()
    add_item(p, "x", teacher="missing")
    assert report(CpSatSolver().solve(p, SolveParams()), 10)["kind"] == "data_error"
    assert describe("failed", "precheck_failed", {})["kind"] == "precheck_failed"
    assert describe("failed", "", {})["kind"] == "failed"
    assert describe("cancelled", "feasible", {})["kind"] == "cancelled"
