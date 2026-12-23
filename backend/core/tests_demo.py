import json
import os
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .models import Application, CandidateProfile, DuplicateCandidate, Job, User
from .services import sync_job_skills


class DemoDocsSeedAndThrottlingTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_openapi_schema_and_swagger_ui_available(self):
        schema_res = self.client.get("/api/schema/")
        self.assertEqual(schema_res.status_code, status.HTTP_200_OK)
        self.assertIn(b"HireFlow API", schema_res.content)

        docs_res = self.client.get("/api/docs/")
        self.assertEqual(docs_res.status_code, status.HTTP_200_OK)
        self.assertIn(b"swagger", docs_res.content.lower())

    def test_seed_demo_command_is_idempotent_and_uses_fake_emails(self):
        call_command("seed_demo")
        users_first = User.objects.count()
        jobs_first = Job.objects.count()
        apps_first = Application.objects.count()
        dups_first = DuplicateCandidate.objects.count()

        self.assertGreaterEqual(users_first, 7)
        self.assertGreaterEqual(jobs_first, 3)
        self.assertGreaterEqual(apps_first, 3)
        self.assertGreaterEqual(dups_first, 1)
        self.assertTrue(all(u.email.endswith("@hireflow.demo") for u in User.objects.all()))

        # Re-running does not duplicate records.
        call_command("seed_demo")
        self.assertEqual(User.objects.count(), users_first)
        self.assertEqual(Job.objects.count(), jobs_first)
        self.assertEqual(Application.objects.count(), apps_first)
        self.assertEqual(DuplicateCandidate.objects.count(), dups_first)

    def test_rate_limits_enforced_on_login_apply_and_webhook(self):
        from django.conf import settings
        from core.views import _ApplyThrottle, _LoginThrottle, _WebhookThrottle

        default_rates = dict(settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"])
        try:
            _LoginThrottle.THROTTLE_RATES = {"login": "2/min"}
            _ApplyThrottle.THROTTLE_RATES = {"apply": "2/min"}
            _WebhookThrottle.THROTTLE_RATES = {"webhook": "2/min"}

            # 1. Login throttle
            r1 = self.client.post("/api/auth/login/", {"email": "x@y.com", "password": "wrong"}, format="json")
            r2 = self.client.post("/api/auth/login/", {"email": "x@y.com", "password": "wrong"}, format="json")
            r3 = self.client.post("/api/auth/login/", {"email": "x@y.com", "password": "wrong"}, format="json")
            self.assertEqual(r1.status_code, status.HTTP_401_UNAUTHORIZED)
            self.assertEqual(r2.status_code, status.HTTP_401_UNAUTHORIZED)
            self.assertEqual(r3.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

            # 2. Webhook throttle
            body = json.dumps({"email": "w@example.com"}).encode("utf-8")
            with override_settings(CAREER_WEBHOOK_SECRET="throttle-test-secret"):
                w1 = self.client.post("/api/webhooks/career-page/", data=body, content_type="application/json")
                w2 = self.client.post("/api/webhooks/career-page/", data=body, content_type="application/json")
                w3 = self.client.post("/api/webhooks/career-page/", data=body, content_type="application/json")
            self.assertNotEqual(w1.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            self.assertNotEqual(w2.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            self.assertEqual(w3.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

            # 3. Apply throttle (authenticated candidate)
            rec = User.objects.create_user(email="r@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
            cand = User.objects.create_user(email="c@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
            CandidateProfile.objects.create(user=cand, full_name="Rate Test")
            job = Job.objects.create(recruiter=rec, title="Role", status=Job.Status.PUBLISHED)
            sync_job_skills(job, ["python"])

            from rest_framework_simplejwt.tokens import RefreshToken
            token = str(RefreshToken.for_user(cand).access_token)
            self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

            a1 = self.client.post("/api/applications/", {"jobId": str(job.id), "resume": "Python"}, format="json")
            a2 = self.client.post("/api/applications/", {"jobId": str(job.id), "resume": "Python"}, format="json")
            a3 = self.client.post("/api/applications/", {"jobId": str(job.id), "resume": "Python"}, format="json")
            self.assertNotEqual(a1.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            self.assertNotEqual(a2.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            self.assertEqual(a3.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        finally:
            _LoginThrottle.THROTTLE_RATES = default_rates
            _ApplyThrottle.THROTTLE_RATES = default_rates
            _WebhookThrottle.THROTTLE_RATES = default_rates
            cache.clear()

    def test_extra_permission_gaps_admin_cannot_apply_and_anon_blocked(self):
        self.assertEqual(self.client.get("/api/dashboard/").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get("/api/segments/").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get("/api/campaigns/").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get("/api/ai-outputs/").status_code, status.HTTP_401_UNAUTHORIZED)

        admin = User.objects.create_superuser(email="adm@example.com", password="AdminPassword!123")
        rec = User.objects.create_user(email="rec@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        job = Job.objects.create(recruiter=rec, title="Dev", status=Job.Status.PUBLISHED)
        sync_job_skills(job, ["python"])

        from rest_framework_simplejwt.tokens import RefreshToken
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(admin).access_token}")
        res = self.client.post("/api/applications/", {"jobId": str(job.id), "resume": "Python"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
