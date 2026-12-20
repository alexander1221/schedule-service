from dataclasses import replace
from datetime import date

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.test import RequestFactory, TestCase
from django.urls import reverse

from accounts.models import User
from scheduler.gaps import Gap
from timetable.models import Semester, Teacher, TeacherGapDecision
from timetable.services.gap_consent import teacher_gap_violations


class GapConsentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("dispatcher@example.org", "test-password")
        self.teacher = Teacher.objects.create(name="T")
        self.sem = Semester.objects.create(name="A", start_date=date(2027, 2, 1))
        self.gap = Gap("teacher", str(self.teacher.pk), "T", (), 3, "odd", 1, 2, 4, 140, 40, 2, 3)
        self.data = dict(semester=self.sem, teacher=self.teacher, author=self.user, reason="record")

    def test_limits_and_revocation(self):
        gaps = [self.gap, replace(self.gap, kind="group")]
        self.assertTrue(teacher_gap_violations(self.sem, gaps)[0].missing_consent)
        first = TeacherGapDecision.objects.create(**self.data, granted=True, minutes=120, per_day=1, per_week=2)
        (error,) = teacher_gap_violations(self.sem, gaps)
        self.assertEqual((error.excess_minutes, error.excess_day, error.excess_week), (20, 1, 1))
        TeacherGapDecision.objects.create(**self.data, granted=True, minutes=140, per_day=2, per_week=3)
        self.assertEqual(teacher_gap_violations(self.sem, gaps), [])
        other = Semester.objects.create(name="B", start_date=date(2027, 9, 1))
        self.assertTrue(teacher_gap_violations(other, gaps)[0].missing_consent)
        revoked = TeacherGapDecision.objects.create(**self.data, granted=False)
        (error,) = teacher_gap_violations(self.sem, gaps)
        self.assertTrue(error.missing_consent)
        self.assertEqual(error.decision_id, revoked.pk)
        with self.assertRaises(ValidationError):
            first.save()

    def test_only_ceilings_are_binding_and_revocation_cannot_keep_them(self):
        data = dict(**self.data, granted=True, minutes=120, per_day=1, per_week=2)
        for key, value in (("max_minutes", 119), ("max_per_day", 1), ("max_per_week", 2)):
            with self.assertRaises(ValidationError):
                TeacherGapDecision.objects.create(**data, **{key: value})
        with self.assertRaises(ValidationError):
            TeacherGapDecision.objects.create(**self.data, granted=False, max_minutes=140)
        TeacherGapDecision.objects.create(**data, max_minutes=140, max_per_day=2, max_per_week=3)
        self.assertEqual(teacher_gap_violations(self.sem, [self.gap]), [])
        (error,) = teacher_gap_violations(self.sem, [replace(self.gap, minutes=141, day_count=3, week_count=4)])
        self.assertEqual((error.excess_minutes, error.excess_day, error.excess_week), (1, 1, 1))

    def test_invalid_decisions(self):
        for fields in (dict(granted=True), dict(minutes=1), dict(reason="  ")):
            with self.assertRaises(ValidationError):
                TeacherGapDecision.objects.create(**(self.data | fields))

    def test_admin_records_session_author(self):
        self.client.force_login(self.user)
        url = reverse("admin:timetable_teachergapdecision_add")
        response = self.client.post(
            url,
            dict(teacher=self.teacher.pk, semester=self.sem.pk, reason="withdraw", author=999),
        )
        self.assertEqual(response.status_code, 302)
        decision = TeacherGapDecision.objects.get()
        self.assertEqual(decision.author, self.user)
        self.assertIsNotNone(decision.created_at)
        for action in ("change", "delete"):
            url = reverse(f"admin:timetable_teachergapdecision_{action}", args=[decision.pk])
            self.assertEqual(self.client.post(url).status_code, 403)

    def test_approval_rechecks_after_revocation(self):
        from scheduler.domain import Assignment, GapLimits, Schedule, Week
        from scheduler.validator import validate
        from tests.helpers import add_item, tiny
        from timetable.services.problem import build_problem, import_problem
        from timetable.services.variants import (
            ApproveError,
            approve_variant,
            load_for_check,
            load_variant,
            save_variant,
        )

        p = tiny()
        rows = []
        for pair in ("2", "4"):
            add_item(p, pair)
            rows.append(Assignment(pair, Week.BOTH, f"1-{pair}", "r1"))
        p.gap_limits["t1"] = GapLimits(140, 1, 1)
        sem, ids = import_problem(p, "Imported")
        self.assertEqual(build_problem(sem).gap_limits, {})
        data = dict(semester=sem, teacher_id=ids.teachers["t1"], author=self.user, reason="test")
        TeacherGapDecision.objects.create(**data, granted=True, minutes=140, per_day=1, per_week=1)
        variant = save_variant(sem, build_problem(sem), ids.schedule(Schedule(rows)), "Test")
        saved = variant.problem_snapshot
        TeacherGapDecision.objects.create(**data, granted=True, minutes=120, per_day=1, per_week=1)
        with self.assertRaisesRegex(ApproveError, "140, предел 120"):
            approve_variant(variant)
        TeacherGapDecision.objects.create(**data, granted=False)
        self.assertTrue(validate(*load_variant(variant)).ok)
        self.assertFalse(validate(*load_for_check(variant)).ok)
        with self.assertRaisesRegex(ApproveError, "нет согласия"):
            approve_variant(variant)
        variant.refresh_from_db()
        self.assertEqual(variant.status, variant.Status.DRAFT)
        self.assertEqual(variant.problem_snapshot, saved)
        TeacherGapDecision.objects.create(**data, granted=True, minutes=140, per_day=1, per_week=1)
        approve_variant(variant)
        self.assertEqual(variant.status, variant.Status.APPROVED)

    def test_only_saved_scenario_can_explore_a_gap_and_approval_needs_real_consent(self):
        from scheduler.domain import Pin, Week
        from scheduler.solver import SolveParams
        from tests.helpers import add_item, tiny
        from timetable.services.problem import import_problem
        from timetable.services.runs import enqueue
        from timetable.services.scenarios import prepare
        from timetable.services.variants import ApproveError, approve_variant, run_and_save

        p = tiny()
        for pair in ("2", "4"):
            add_item(p, pair)
            p.pins.append(Pin(pair, Week.BOTH, f"1-{pair}"))
        sem, ids = import_problem(p, "Draft")
        teacher = ids.teachers["t1"]
        rule = dict(rule="teacher_gap_draft", teacher_id=str(teacher), minutes=140, per_day=1, per_week=1)
        options = dict(teacher_allowances=[rule], visit_allowance=None, preset_id=None, reference_variant_id=None)
        with self.assertRaisesRegex(ValueError, "сохранённом сценарии"):
            enqueue(sem, teacher_allowances=[rule])
        snapshot, _, _ = prepare(sem, options)
        self.assertEqual(snapshot["source"]["problem"]["teacher_allowances"], [])
        scenario = sem.scenarios.create(name="Draft", options=options, source_digest=snapshot["digest"])
        run = enqueue(sem, scenario=scenario, snapshot=snapshot, teacher_allowances=[rule])
        _, variants = run_and_save(sem, SolveParams(time_limit_s=5, workers=1, variants=1), run=run)
        (variant,) = variants
        self.assertEqual([d["actual"] for d in variant.params["departures"]], [140, 140])
        self.assertFalse(TeacherGapDecision.objects.filter(semester=sem).exists())
        with self.assertRaisesRegex(ApproveError, "нет согласия"):
            approve_variant(variant)
        TeacherGapDecision.objects.create(
            semester=sem,
            teacher_id=teacher,
            author=self.user,
            reason="test",
            granted=True,
            minutes=140,
            per_day=1,
            per_week=1,
        )
        approve_variant(variant)
        self.assertEqual(variant.status, variant.Status.APPROVED)

    def test_extension_cannot_bypass_consent_and_current_ceiling_controls_approval(self):
        from scheduler.domain import Pin, Week
        from scheduler.solver import SolveParams
        from scheduler.validator import validate
        from tests.helpers import add_item, tiny
        from timetable.services.problem import import_problem
        from timetable.services.runs import enqueue
        from timetable.services.scenarios import prepare
        from timetable.services.variants import ApproveError, approve_variant, load_for_check, run_and_save

        p = tiny()
        for pair in ("2", "4"):
            add_item(p, pair)
            p.pins.append(Pin(pair, Week.BOTH, f"1-{pair}"))
        sem, ids = import_problem(p, "Extension")
        teacher = ids.teachers["t1"]
        data = dict(semester=sem, teacher_id=teacher, author=self.user, reason="test", granted=True)
        TeacherGapDecision.objects.create(**data, minutes=110, max_minutes=120, per_day=1, per_week=1)
        rule = dict(rule="teacher_gap_extension", teacher_id=str(teacher), minutes=140, per_day=1, per_week=1)
        options = dict(teacher_allowances=[rule], visit_allowance=None, preset_id=None, reference_variant_id=None)
        with self.assertRaises(ValueError):
            enqueue(sem, teacher_allowances=[rule])
        snapshot, _, _ = prepare(sem, options)
        scenario = sem.scenarios.create(name="Extension", options=options, source_digest=snapshot["digest"])
        run = enqueue(sem, scenario=scenario, snapshot=snapshot, teacher_allowances=[rule])
        _, variants = run_and_save(sem, SolveParams(time_limit_s=5, workers=1, variants=1), run=run)
        (variant,) = variants
        self.assertEqual([d["baseline"] for d in variant.params["departures"]], [120, 120])
        self.client.force_login(self.user)
        url = f"/api/v1/variants/{variant.pk}/check"

        def verify_review(status):
            preview = self.client.post(url, {"moves": []}, content_type="application/json").json()
            self.assertEqual(preview["ok"], status == "granted")
            self.assertEqual(
                [(d["baseline"], d["limit"], d["actual"], d["status"]) for d in preview["departures"]],
                [(120, 140, 140, status)] * 2,
            )

        verify_review("blocked")
        with self.assertRaisesRegex(ApproveError, "140, предел 120"):
            approve_variant(variant)
        TeacherGapDecision.objects.create(**data, minutes=110, max_minutes=140, per_day=1, per_week=1)
        verify_review("granted")
        report = validate(*load_for_check(variant))
        self.assertTrue(report.ok)
        self.assertEqual(len(report.warnings), 2)
        approve_variant(variant)
        self.assertEqual(variant.status, variant.Status.APPROVED)

    def test_api_token_cannot_record_a_decision(self):
        request = RequestFactory().post("/")
        request.user = self.user
        request.api_token = object()
        model_admin = admin.site.get_model_admin(TeacherGapDecision)
        self.assertFalse(model_admin.has_add_permission(request))
