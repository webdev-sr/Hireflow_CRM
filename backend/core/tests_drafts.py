import os
from unittest.mock import patch
from django.core import mail
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .models import AIOutput, Application, CandidateProfile, EmailQueue, Job, User
from .services import sync_job_skills
from .tasks import send_email_queue_item_task


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class AIDraftsAndEmailApprovalTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.rec1 = User.objects.create_user(email="rec1@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.rec2 = User.objects.create_user(email="rec2@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.cand = User.objects.create_user(email="alice@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.prof = CandidateProfile.objects.create(user=self.cand, full_name="Alice Dev")
        self.job = Job.objects.create(recruiter=self.rec1, title="Backend Engineer", status=Job.Status.PUBLISHED)
        sync_job_skills(self.job, ["python", "django"])
        self.app = Application.objects.create(
            job=self.job,
            candidate=self.prof,
            name="Alice Dev",
            email=self.cand.email,
            resume="Python Django",
        )

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post("/api/auth/login/", {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_all_draft_types_stay_draft_and_never_queue_or_send(self):
        self.assertEqual(AIOutput._meta.db_table, "ai_outputs")
        self.assertEqual(EmailQueue._meta.db_table, "email_queue")

        self._login(self.rec1.email, "RecPassword!123")
        for output_type in AIOutput.OutputType.values:
            payload = {"output_type": output_type}
            if output_type == "JOB_DESCRIPTION":
                payload["jobId"] = str(self.job.id)
            else:
                payload["applicationId"] = str(self.app.id)
            res = self.client.post("/api/ai-outputs/", payload, format="json")
            self.assertEqual(res.status_code, status.HTTP_201_CREATED, f"{output_type}: {res.data}")
            self.assertEqual(res.data["status"], "DRAFT")
            self.assertIsNone(res.data["approved_by_email"])
            self.assertIsNone(res.data["approved_at"])

        self.assertEqual(AIOutput.objects.count(), 6)
        self.assertEqual(EmailQueue.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_unapproved_draft_can_never_be_sent(self):
        draft = AIOutput.objects.create(
            output_type=AIOutput.OutputType.REJECTION,
            application=self.app,
            job=self.job,
            content_json={"subject": "Subj", "body": "Body"},
            status=AIOutput.Status.DRAFT,
            created_by=self.rec1,
        )
        rejected = AIOutput.objects.create(
            output_type=AIOutput.OutputType.REJECTION,
            application=self.app,
            job=self.job,
            content_json={"subject": "Subj", "body": "Body"},
            status=AIOutput.Status.REJECTED,
            created_by=self.rec1,
        )
        jd_approved = AIOutput.objects.create(
            output_type=AIOutput.OutputType.JOB_DESCRIPTION,
            job=self.job,
            content_json={"title": "Eng", "description": "Desc"},
            status=AIOutput.Status.APPROVED,
            created_by=self.rec1,
            approved_by=self.rec1,
        )
        missing_meta = AIOutput.objects.create(
            output_type=AIOutput.OutputType.SHORTLIST,
            application=self.app,
            job=self.job,
            content_json={"subject": "Subj", "body": "Body"},
            status=AIOutput.Status.APPROVED,
            created_by=self.rec1,
        )

        # Even if inserted directly into email_queue bypassing services, worker refuses every single one.
        for bad_output in (draft, rejected, None, jd_approved, missing_meta):
            q = EmailQueue.objects.create(
                ai_output=bad_output,
                recipient_email=self.cand.email,
                subject="Should never send",
                body="Blocked body",
                status=EmailQueue.Status.QUEUED,
            )
            outcome = send_email_queue_item_task(str(q.id))
            self.assertEqual(outcome, "REFUSED_UNAPPROVED")
            q.refresh_from_db()
            self.assertEqual(q.status, EmailQueue.Status.FAILED)

        self.assertEqual(len(mail.outbox), 0)

    def test_edit_approve_queue_send_and_reject_flow_with_permissions(self):
        self._login(self.rec1.email, "RecPassword!123")
        create_res = self.client.post(
            "/api/ai-outputs/",
            {"output_type": "SHORTLIST", "applicationId": str(self.app.id)},
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        draft_id = create_res.data["id"]

        # Edit draft; spoofed to_email is ignored.
        edit_res = self.client.patch(
            f"/api/ai-outputs/{draft_id}/",
            {"content_json": {"subject": "Edited Subject", "body": "Edited Body", "to_email": "hacker@example.com"}},
            format="json",
        )
        self.assertEqual(edit_res.status_code, status.HTTP_200_OK)
        self.assertEqual(edit_res.data["content_json"]["to_email"], self.cand.email)
        self.assertEqual(edit_res.data["content_json"]["subject"], "Edited Subject")

        # Candidate & unrelated recruiter cannot access, edit, approve, or reject.
        self._login(self.cand.email, "CandPassword!123")
        self.assertEqual(self.client.get("/api/ai-outputs/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get("/api/email-queue/").status_code, status.HTTP_403_FORBIDDEN)
        self._login(self.rec2.email, "RecPassword!123")
        self.assertEqual(self.client.post(f"/api/ai-outputs/{draft_id}/approve/").status_code, status.HTTP_403_FORBIDDEN)

        # Owning recruiter approves -> queued in email_queue with approved_by & approved_at.
        self._login(self.rec1.email, "RecPassword!123")
        with patch("core.tasks.send_email_queue_item_task.delay") as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                approve_res = self.client.post(f"/api/ai-outputs/{draft_id}/approve/")
        self.assertEqual(approve_res.status_code, status.HTTP_200_OK, approve_res.data)
        self.assertEqual(approve_res.data["status"], "APPROVED")
        self.assertEqual(approve_res.data["approved_by_email"], self.rec1.email)
        self.assertIsNotNone(approve_res.data["approved_at"])

        queued = EmailQueue.objects.get(ai_output_id=draft_id)
        mock_delay.assert_called_once_with(str(queued.id))

        # Worker sends approved email cleanly.
        send_result = send_email_queue_item_task(str(queued.id))
        self.assertEqual(send_result, "SENT")
        queued.refresh_from_db()
        self.assertEqual(queued.status, EmailQueue.Status.SENT)
        self.assertIsNotNone(queued.sent_at)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, "Edited Subject")
        self.assertEqual(mail.outbox[0].to, [self.cand.email])

        # Rejected draft never enters email_queue.
        rej_draft = self.client.post(
            "/api/ai-outputs/",
            {"output_type": "REJECTION", "applicationId": str(self.app.id)},
            format="json",
        ).data["id"]
        rej_res = self.client.post(f"/api/ai-outputs/{rej_draft}/reject/")
        self.assertEqual(rej_res.status_code, status.HTTP_200_OK)
        self.assertEqual(rej_res.data["status"], "REJECTED")
        self.assertFalse(EmailQueue.objects.filter(ai_output_id=rej_draft).exists())

        # Approving non-email JOB_DESCRIPTION does NOT enter email_queue.
        jd_id = self.client.post(
            "/api/ai-outputs/",
            {"output_type": "JOB_DESCRIPTION", "jobId": str(self.job.id)},
            format="json",
        ).data["id"]
        self.assertEqual(self.client.post(f"/api/ai-outputs/{jd_id}/approve/").status_code, status.HTTP_200_OK)
        self.assertFalse(EmailQueue.objects.filter(ai_output_id=jd_id).exists())
