from datetime import timedelta
import os
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import (
    Application,
    ApplicationStatusHistory,
    CandidateProfile,
    Interview,
    InterviewFeedback,
    Job,
    User,
)
from .services import sync_job_skills


class PipelineAndInterviewsTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.admin = User.objects.create_superuser(email="admin@example.com", password="AdminPassword!123")
        self.rec1 = User.objects.create_user(email="rec1@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.rec2 = User.objects.create_user(email="rec2@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.cand1 = User.objects.create_user(email="cand1@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.prof1 = CandidateProfile.objects.create(user=self.cand1, full_name="Alice Dev")
        self.cand2 = User.objects.create_user(email="cand2@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.prof2 = CandidateProfile.objects.create(user=self.cand2, full_name="Bob Dev")

        self.job = Job.objects.create(recruiter=self.rec1, title="Backend Engineer", status=Job.Status.PUBLISHED)
        sync_job_skills(self.job, ["python", "django"])

        self.app = Application.objects.create(
            job=self.job,
            candidate=self.prof1,
            name="Alice Dev",
            email=self.cand1.email,
            resume="Python Django experience",
            status=Application.Status.SUBMITTED,
        )
        ApplicationStatusHistory.objects.create(
            application=self.app,
            changed_by=self.cand1,
            old_status="",
            new_status="SUBMITTED",
            note="Initial submit",
        )

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post("/api/auth/login/", {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_full_pipeline_lifecycle_interviews_and_feedback(self):
        self.assertEqual(Interview._meta.db_table, "interviews")
        self.assertEqual(InterviewFeedback._meta.db_table, "interview_feedback")

        self._login(self.rec1.email, "RecPassword!123")

        # SUBMITTED -> UNDER_REVIEW -> SHORTLISTED
        res = self.client.patch(f"/api/applications/{self.app.id}/status/", {"status": "UNDER_REVIEW"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        res = self.client.patch(f"/api/applications/{self.app.id}/status/", {"status": "SHORTLISTED"}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        # Scheduling an interview moves SHORTLISTED -> INTERVIEW_SCHEDULED automatically.
        iv_time = (timezone.now() + timedelta(days=2)).isoformat()
        iv_res = self.client.post(
            f"/api/applications/{self.app.id}/interviews/",
            {
                "round_name": "Technical Round 1",
                "scheduled_at": iv_time,
                "duration_minutes": 60,
                "location_or_link": "https://meet.example.com/abc",
                "interviewer_name": "Lead Dev",
            },
            format="json",
        )
        self.assertEqual(iv_res.status_code, status.HTTP_201_CREATED, iv_res.data)
        iv_id = iv_res.data["id"]

        self.app.refresh_from_db()
        self.assertEqual(self.app.status, Application.Status.INTERVIEW_SCHEDULED)

        # Submitting feedback with mark_completed=True -> INTERVIEW_COMPLETED.
        fb_res = self.client.post(
            f"/api/interviews/{iv_id}/feedback/",
            {
                "rating": 5,
                "recommendation": "STRONG_YES",
                "strengths": "Great Django depth",
                "concerns": "None",
                "notes": "Private recruiter note",
                "mark_completed": True,
            },
            format="json",
        )
        self.assertEqual(fb_res.status_code, status.HTTP_201_CREATED, fb_res.data)
        self.app.refresh_from_db()
        self.assertEqual(self.app.status, Application.Status.INTERVIEW_COMPLETED)

        # Candidate sees own interview schedule but NOT private feedback.
        self._login(self.cand1.email, "CandPassword!123")
        cand_iv = self.client.get(f"/api/applications/{self.app.id}/interviews/")
        self.assertEqual(cand_iv.status_code, status.HTTP_200_OK)
        self.assertEqual(len(cand_iv.data), 1)
        self.assertEqual(cand_iv.data[0]["feedback"], [])

        # OFFERED -> HIRED
        self._login(self.rec1.email, "RecPassword!123")
        self.assertEqual(
            self.client.patch(f"/api/applications/{self.app.id}/status/", {"status": "OFFERED"}, format="json").status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self.client.patch(f"/api/applications/{self.app.id}/status/", {"status": "HIRED"}, format="json").status_code,
            status.HTTP_200_OK,
        )

        # Terminal state HIRED cannot transition or schedule interviews.
        self.assertEqual(
            self.client.patch(f"/api/applications/{self.app.id}/status/", {"status": "REJECTED"}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.post(
                f"/api/applications/{self.app.id}/interviews/",
                {"round_name": "Extra", "scheduled_at": iv_time},
                format="json",
            ).status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # Immutable history rows recorded for all 7 stages.
        statuses = list(
            ApplicationStatusHistory.objects.filter(application=self.app)
            .order_by("created_at")
            .values_list("new_status", flat=True)
        )
        self.assertEqual(
            statuses,
            [
                "SUBMITTED",
                "UNDER_REVIEW",
                "SHORTLISTED",
                "INTERVIEW_SCHEDULED",
                "INTERVIEW_COMPLETED",
                "OFFERED",
                "HIRED",
            ],
        )

    def test_invalid_transitions_and_role_permissions(self):
        self._login(self.rec1.email, "RecPassword!123")
        for invalid in ("HIRED", "OFFERED", "INTERVIEW_SCHEDULED", "INTERVIEW_COMPLETED"):
            res = self.client.patch(f"/api/applications/{self.app.id}/status/", {"status": invalid}, format="json")
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST, f"SUBMITTED -> {invalid}")

        # Recruiter cannot withdraw on behalf of candidate.
        self.assertEqual(
            self.client.patch(f"/api/applications/{self.app.id}/status/", {"status": "WITHDRAWN"}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Unrelated recruiter cannot manage interviews or feedback.
        iv = Interview.objects.create(
            application=self.app,
            round_name="Screen",
            scheduled_at=timezone.now() + timedelta(days=1),
            created_by=self.rec1,
        )
        self._login(self.rec2.email, "RecPassword!123")
        self.assertEqual(
            self.client.get(f"/api/applications/{self.app.id}/interviews/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(f"/api/interviews/{iv.id}/", {"status": "CANCELLED"}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                f"/api/interviews/{iv.id}/feedback/",
                {"rating": 3, "recommendation": "NEUTRAL"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Candidate 2 cannot withdraw or read Candidate 1's interviews.
        self._login(self.cand2.email, "CandPassword!123")
        self.assertEqual(
            self.client.post(f"/api/applications/{self.app.id}/withdraw/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get(f"/api/applications/{self.app.id}/interviews/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Candidate 1 cannot schedule interviews or submit feedback, CAN withdraw own application.
        self._login(self.cand1.email, "CandPassword!123")
        self.assertEqual(
            self.client.post(
                f"/api/applications/{self.app.id}/interviews/",
                {"round_name": "Hack", "scheduled_at": (timezone.now() + timedelta(days=1)).isoformat()},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                f"/api/interviews/{iv.id}/feedback/",
                {"rating": 5, "recommendation": "STRONG_YES"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        withdraw_res = self.client.post(f"/api/applications/{self.app.id}/withdraw/")
        self.assertEqual(withdraw_res.status_code, status.HTTP_200_OK)
        self.assertEqual(withdraw_res.data["status"], "WITHDRAWN")

        # Cannot withdraw twice (already terminal).
        self.assertEqual(
            self.client.post(f"/api/applications/{self.app.id}/withdraw/").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
