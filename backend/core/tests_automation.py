from datetime import timedelta
import json
import os
from unittest.mock import MagicMock, patch
from celery.exceptions import Retry
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import (
    Application,
    ApplicationStatusHistory,
    AutomationLog,
    CandidateProfile,
    Interview,
    Job,
    User,
    WebhookDelivery,
)
from .services import sync_job_skills
from .services_automation import compute_webhook_signature
from .tasks_automation import (
    close_expired_jobs_task,
    deliver_webhook_task,
    flag_stuck_applications_task,
    generate_weekly_report_task,
    send_interview_reminders_task,
)


@override_settings(
    CRM_WEBHOOK_URL="http://crm.test/webhook",
    CRM_WEBHOOK_SECRET="test-crm-hmac-secret-1234",
    WEBHOOK_MAX_ATTEMPTS=3,
    WEBHOOK_RETRY_BASE_SECONDS=2,
)
class AutomationAndWebhooksTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.admin = User.objects.create_superuser(email="admin@example.com", password="AdminPassword!123")
        self.rec = User.objects.create_user(email="rec@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.cand = User.objects.create_user(email="cand@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.prof = CandidateProfile.objects.create(user=self.cand, full_name="Ravi Dev")
        self.job = Job.objects.create(
            recruiter=self.rec,
            title="Python Dev",
            status=Job.Status.PUBLISHED,
            closing_date=timezone.localdate() + timedelta(days=5),
        )
        sync_job_skills(self.job, ["python"])
        self.app = Application.objects.create(
            job=self.job,
            candidate=self.prof,
            name="Ravi Dev",
            email=self.cand.email,
            resume="Python backend",
            status=Application.Status.SUBMITTED,
        )
        self.initial_history = ApplicationStatusHistory.objects.create(
            application=self.app,
            changed_by=self.cand,
            old_status="",
            new_status="SUBMITTED",
            note="Initial",
        )

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post("/api/auth/login/", {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_status_change_queues_notification_and_hmac_webhook_delivery(self):
        self.assertEqual(WebhookDelivery._meta.db_table, "webhook_deliveries")
        self.assertEqual(AutomationLog._meta.db_table, "automation_logs")

        self._login(self.rec.email, "RecPassword!123")
        with patch("core.tasks_automation.deliver_webhook_task.delay") as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                res = self.client.patch(
                    f"/api/applications/{self.app.id}/status/",
                    {"status": "SHORTLISTED"},
                    format="json",
                )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(WebhookDelivery.objects.count(), 1)
        delivery = WebhookDelivery.objects.first()
        mock_delay.assert_called_once_with(str(delivery.id))
        self.assertTrue(
            AutomationLog.objects.filter(
                task_name="status_change_notification",
                status=AutomationLog.Status.SUCCESS,
            ).exists()
        )

        # Deliver succeeds and sends valid HMAC-SHA256 signature.
        ok_resp = MagicMock(status_code=200)
        with patch("core.tasks_automation.requests.post", return_value=ok_resp) as mock_post:
            result = deliver_webhook_task(str(delivery.id))

        self.assertEqual(result, "DELIVERED")
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, WebhookDelivery.Status.DELIVERED)
        self.assertEqual(delivery.attempts, 1)
        self.assertIsNotNone(delivery.delivered_at)

        sent_body = mock_post.call_args.kwargs["data"]
        sent_sig = mock_post.call_args.kwargs["headers"]["X-Signature"]
        self.assertEqual(sent_sig, compute_webhook_signature(sent_body, "test-crm-hmac-secret-1234"))

    def test_webhook_exponential_backoff_retries_then_failed(self):
        delivery = WebhookDelivery.objects.create(
            target_url="http://crm.test/webhook",
            event_type="application.status_changed",
            payload_json={"event": "test"},
            status=WebhookDelivery.Status.PENDING,
            max_attempts=3,
        )
        fail_resp = MagicMock(status_code=500)

        with patch("core.tasks_automation.requests.post", return_value=fail_resp):
            with patch.object(deliver_webhook_task, "retry", side_effect=Retry("retry")) as mock_retry:
                # Attempt 1 -> retry in 2s
                with self.assertRaises(Retry):
                    deliver_webhook_task(str(delivery.id))
                self.assertEqual(mock_retry.call_args.kwargs["countdown"], 2)

                # Attempt 2 -> retry in 4s
                with self.assertRaises(Retry):
                    deliver_webhook_task(str(delivery.id))
                self.assertEqual(mock_retry.call_args.kwargs["countdown"], 4)

                # Attempt 3 -> FAILED permanently (no retry raised)
                final = deliver_webhook_task(str(delivery.id))
                self.assertEqual(final, "FAILED")

        delivery.refresh_from_db()
        self.assertEqual(delivery.status, WebhookDelivery.Status.FAILED)
        self.assertEqual(delivery.attempts, 3)
        self.assertIsNone(delivery.next_retry_at)
        self.assertEqual(
            AutomationLog.objects.filter(
                task_name="deliver_webhook_task",
                status=AutomationLog.Status.FAILED,
                related_object_id=str(delivery.id),
            ).count(),
            3,
        )

    def test_mock_crm_receiver_verifies_hmac_signature(self):
        body = json.dumps({"event": "ping"}).encode("utf-8")
        self.assertEqual(
            self.client.post(
                "/api/webhooks/mock-crm/",
                data=body,
                content_type="application/json",
                HTTP_X_SIGNATURE="sha256=bad",
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        valid_sig = compute_webhook_signature(body, "test-crm-hmac-secret-1234")
        self.assertEqual(
            self.client.post(
                "/api/webhooks/mock-crm/",
                data=body,
                content_type="application/json",
                HTTP_X_SIGNATURE=valid_sig,
            ).status_code,
            status.HTTP_200_OK,
        )

    def test_beat_scheduled_jobs_idempotent_and_never_change_application_status(self):
        # 1. Interview reminders within 24h (not 48h).
        Interview.objects.create(
            application=self.app,
            round_name="Soon Round",
            scheduled_at=timezone.now() + timedelta(hours=12),
            created_by=self.rec,
        )
        Interview.objects.create(
            application=self.app,
            round_name="Later Round",
            scheduled_at=timezone.now() + timedelta(hours=48),
            created_by=self.rec,
        )
        r1 = send_interview_reminders_task()
        self.assertEqual(r1["created"], 1)
        r2 = send_interview_reminders_task()
        self.assertEqual(r2["created"], 0)
        self.assertEqual(r2["skipped"], 1)

        # 2. Stuck application unchanged for >= 5 days (alert only, status stays SUBMITTED!).
        old_ts = timezone.now() - timedelta(days=6)
        ApplicationStatusHistory.objects.filter(pk=self.initial_history.pk).update(created_at=old_ts)
        Application.objects.filter(pk=self.app.pk).update(created_at=old_ts)

        s1 = flag_stuck_applications_task()
        self.assertEqual(s1["alerted"], 1)
        s2 = flag_stuck_applications_task()
        self.assertEqual(s2["alerted"], 0)
        self.assertEqual(s2["skipped"], 1)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, Application.Status.SUBMITTED)

        # 3. Close expired jobs only (never touches applications).
        expired_job = Job.objects.create(
            recruiter=self.rec,
            title="Expired Job",
            status=Job.Status.PUBLISHED,
            closing_date=timezone.localdate() - timedelta(days=2),
        )
        c1 = close_expired_jobs_task()
        self.assertEqual(c1["closed_count"], 1)
        expired_job.refresh_from_db()
        self.assertEqual(expired_job.status, Job.Status.CLOSED)
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.Status.PUBLISHED)
        c2 = close_expired_jobs_task()
        self.assertEqual(c2["closed_count"], 0)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, Application.Status.SUBMITTED)

        # 4. Weekly report is idempotent within the same ISO week.
        w1 = generate_weekly_report_task()
        self.assertEqual(w1["status"], "created")
        w2 = generate_weekly_report_task()
        self.assertEqual(w2["status"], "skipped")

        # 5. Admin-only monitor endpoints.
        self._login(self.rec.email, "RecPassword!123")
        self.assertEqual(self.client.get("/api/admin/automation-logs/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get("/api/admin/webhook-deliveries/").status_code, status.HTTP_403_FORBIDDEN)
        self._login(self.cand.email, "CandPassword!123")
        self.assertEqual(self.client.get("/api/admin/automation-logs/").status_code, status.HTTP_403_FORBIDDEN)
        self._login(self.admin.email, "AdminPassword!123")
        self.assertEqual(self.client.get("/api/admin/automation-logs/").status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get("/api/admin/webhook-deliveries/").status_code, status.HTTP_200_OK)
