import csv
from datetime import timedelta
import io
import os
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import (
    Application,
    ApplicationStatusHistory,
    AutomationLog,
    CandidateProfile,
    EmailQueue,
    Job,
    User,
    WebhookDelivery,
)
from .services import sync_job_skills
from .services_dashboard import sanitize_csv_cell


class DashboardAndReportsTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.admin = User.objects.create_superuser(email="admin@example.com", password="AdminPassword!123")
        self.rec1 = User.objects.create_user(email="rec1@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.rec2 = User.objects.create_user(email="rec2@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.c1 = User.objects.create_user(email="c1@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.p1 = CandidateProfile.objects.create(user=self.c1, full_name="Alice", source=CandidateProfile.Source.SELF_REGISTER)
        self.c2 = User.objects.create_user(email="c2@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.p2 = CandidateProfile.objects.create(user=self.c2, full_name="=SUM(1,1)", source=CandidateProfile.Source.CSV_IMPORT)
        self.c3 = User.objects.create_user(email="c3@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.p3 = CandidateProfile.objects.create(user=self.c3, full_name="Cara", source=CandidateProfile.Source.CAREER_WEBHOOK)

        self.job1 = Job.objects.create(recruiter=self.rec1, title="Backend Dev", status=Job.Status.PUBLISHED)
        self.job1_empty = Job.objects.create(recruiter=self.rec1, title="Empty Role", status=Job.Status.DRAFT)
        self.job2 = Job.objects.create(recruiter=self.rec2, title="Frontend Dev", status=Job.Status.PUBLISHED)
        sync_job_skills(self.job1, ["python"])
        sync_job_skills(self.job1_empty, ["sql"])
        sync_job_skills(self.job2, ["react"])

        now = timezone.now()
        # App 1 (rec1): hired in exactly 4 days
        self.app1 = Application.objects.create(
            job=self.job1, candidate=self.p1, name="Alice", email=self.c1.email,
            resume="Python", status=Application.Status.HIRED, source="WEB",
        )
        h1_sub = ApplicationStatusHistory.objects.create(application=self.app1, old_status="", new_status="SUBMITTED")
        h1_hir = ApplicationStatusHistory.objects.create(application=self.app1, old_status="OFFERED", new_status="HIRED")
        ApplicationStatusHistory.objects.filter(pk=h1_sub.pk).update(created_at=now - timedelta(days=4))
        ApplicationStatusHistory.objects.filter(pk=h1_hir.pk).update(created_at=now)

        # App 2 (rec1): formula-injection name in CSV source, SHORTLISTED
        self.app2 = Application.objects.create(
            job=self.job1, candidate=self.p2, name="=cmd|'/C calc'!A0", email=self.c2.email,
            resume="Python", status=Application.Status.SHORTLISTED, source="CSV",
        )
        ApplicationStatusHistory.objects.create(application=self.app2, old_status="", new_status="SUBMITTED")

        # App 3 (rec2): hired in exactly 10 days
        self.app3 = Application.objects.create(
            job=self.job2, candidate=self.p3, name="Cara", email=self.c3.email,
            resume="React", status=Application.Status.HIRED, source="WEBHOOK",
        )
        h3_sub = ApplicationStatusHistory.objects.create(application=self.app3, old_status="", new_status="SUBMITTED")
        h3_hir = ApplicationStatusHistory.objects.create(application=self.app3, old_status="OFFERED", new_status="HIRED")
        ApplicationStatusHistory.objects.filter(pk=h3_sub.pk).update(created_at=now - timedelta(days=10))
        ApplicationStatusHistory.objects.filter(pk=h3_hir.pk).update(created_at=now)

        # Automation monitor seed rows
        AutomationLog.objects.create(task_name="task_a", status=AutomationLog.Status.SUCCESS, duration_ms=10)
        AutomationLog.objects.create(task_name="task_a", status=AutomationLog.Status.FAILED, duration_ms=20)
        EmailQueue.objects.create(recipient_email="a@b.com", subject="Hi", body="Body", status=EmailQueue.Status.SENT)
        WebhookDelivery.objects.create(
            target_url="http://crm.test", event_type="evt", status=WebhookDelivery.Status.DELIVERED, attempts=2
        )
        WebhookDelivery.objects.create(
            target_url="http://crm.test", event_type="evt", status=WebhookDelivery.Status.FAILED, attempts=3
        )

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post("/api/auth/login/", {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_sanitize_csv_cell_neutralizes_formulas(self):
        self.assertEqual(sanitize_csv_cell("=SUM(1,1)"), "'=SUM(1,1)")
        self.assertEqual(sanitize_csv_cell("+1+1"), "'+1+1")
        self.assertEqual(sanitize_csv_cell("-2+3"), "'-2+3")
        self.assertEqual(sanitize_csv_cell("@HYPERLINK(1)"), "'@HYPERLINK(1)")
        self.assertEqual(sanitize_csv_cell("  =cmd"), "'  =cmd")
        self.assertEqual(sanitize_csv_cell("Alice"), "Alice")

    def test_admin_and_recruiter_calculations_and_scoping(self):
        # Candidate blocked
        self._login(self.c1.email, "CandPassword!123")
        self.assertEqual(self.client.get("/api/dashboard/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get("/api/dashboard/export.csv").status_code, status.HTTP_403_FORBIDDEN)

        # Recruiter 1 sees only own 2 jobs (including 0-app Empty Role) & 2 apps (avg time-to-hire = 4.0d)
        self._login(self.rec1.email, "RecPassword!123")
        r1 = self.client.get("/api/dashboard/")
        self.assertEqual(r1.status_code, status.HTTP_200_OK, r1.data)
        self.assertEqual(r1.data["scope"], "own")
        self.assertEqual(r1.data["totals"], {"jobs": 2, "applications": 2})
        self.assertEqual(r1.data["time_to_hire"]["hired_count"], 1)
        self.assertAlmostEqual(r1.data["time_to_hire"]["avg_days"], 4.0, delta=0.05)
        per_job = {j["title"]: j["applications"] for j in r1.data["applications_per_job"]}
        self.assertEqual(per_job, {"Backend Dev": 2, "Empty Role": 0})
        self.assertIsNone(r1.data["automation_monitor"]["webhooks"])

        # Admin sees all 3 jobs & 3 apps (avg time-to-hire = (4 + 10) / 2 = 7.0d) + full automation monitor
        self._login(self.admin.email, "AdminPassword!123")
        adm = self.client.get("/api/dashboard/")
        self.assertEqual(adm.status_code, status.HTTP_200_OK, adm.data)
        self.assertEqual(adm.data["scope"], "all")
        self.assertEqual(adm.data["totals"], {"jobs": 3, "applications": 3})
        self.assertEqual(adm.data["time_to_hire"]["hired_count"], 2)
        self.assertAlmostEqual(adm.data["time_to_hire"]["avg_days"], 7.0, delta=0.05)
        self.assertAlmostEqual(adm.data["time_to_hire"]["min_days"], 4.0, delta=0.05)
        self.assertAlmostEqual(adm.data["time_to_hire"]["max_days"], 10.0, delta=0.05)

        funnel = {row["status"]: row["count"] for row in adm.data["funnel"]}
        self.assertEqual(funnel["HIRED"], 2)
        self.assertEqual(funnel["SHORTLISTED"], 1)
        self.assertEqual(funnel["SUBMITTED"], 0)

        app_sources = {s["source"]: s["count"] for s in adm.data["source_analytics"]["applications"]}
        self.assertEqual(app_sources, {"WEB": 1, "CSV": 1, "WEBHOOK": 1})

        monitor = adm.data["automation_monitor"]
        self.assertEqual(monitor["task_totals"]["SUCCESS"], 1)
        self.assertEqual(monitor["task_totals"]["FAILED"], 1)
        self.assertEqual(monitor["email_queue"]["SENT"], 1)
        self.assertEqual(monitor["webhooks"]["DELIVERED"], 1)
        self.assertEqual(monitor["webhooks"]["FAILED"], 1)
        self.assertEqual(monitor["webhooks"]["retried_count"], 2)

    def test_csv_export_scoped_and_formula_injection_safe(self):
        self._login(self.rec1.email, "RecPassword!123")
        res = self.client.get("/api/dashboard/export.csv")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", res["Content-Type"])

        rows = list(csv.reader(io.StringIO(res.content.decode("utf-8"))))
        # Header + 2 own applications (rec2's app excluded)
        self.assertEqual(len(rows), 3)
        names = [r[2] for r in rows[1:]]
        self.assertIn("'=cmd|'/C calc'!A0", names)
        self.assertNotIn("Cara", names)
