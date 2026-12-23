import os
from django.core import mail
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .models import Campaign, CampaignEvent, CandidateProfile, Job, Segment, User
from .services_intake import sync_candidate_skills


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class CampaignsAndOptOutTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.rec1 = User.objects.create_user(email="rec1@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.rec2 = User.objects.create_user(email="rec2@example.com", password="RecPassword!123", role=User.Role.RECRUITER)

        self.opt_in_user = User.objects.create_user(email="in@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.opt_in_prof = CandidateProfile.objects.create(
            user=self.opt_in_user, full_name="Opt In", location="Chennai", marketing_opt_in=True
        )
        sync_candidate_skills(self.opt_in_prof, ["python", "django"])

        self.opt_out_user = User.objects.create_user(email="out@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.opt_out_prof = CandidateProfile.objects.create(
            user=self.opt_out_user, full_name="Opt Out", location="Chennai", marketing_opt_in=False
        )
        sync_candidate_skills(self.opt_out_prof, ["python"])

        self.late_opt_out_user = User.objects.create_user(email="late@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.late_opt_out_prof = CandidateProfile.objects.create(
            user=self.late_opt_out_user, full_name="Late Opt Out", location="Chennai", marketing_opt_in=True
        )
        sync_candidate_skills(self.late_opt_out_prof, ["python"])

        self.other_city_user = User.objects.create_user(email="mumbai@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.other_city_prof = CandidateProfile.objects.create(
            user=self.other_city_user, full_name="Other City", location="Mumbai", marketing_opt_in=True
        )
        sync_candidate_skills(self.other_city_prof, ["python"])

        self.job = Job.objects.create(recruiter=self.rec1, title="Python Role", status=Job.Status.PUBLISHED)

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post("/api/auth/login/", {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_segments_approval_and_opted_out_always_excluded(self):
        self.assertEqual(Segment._meta.db_table, "segments")
        self.assertEqual(Campaign._meta.db_table, "campaigns")
        self.assertEqual(CampaignEvent._meta.db_table, "campaign_events")

        # Candidates cannot access segments or campaigns.
        self._login(self.opt_in_user.email, "CandPassword!123")
        self.assertEqual(self.client.get("/api/segments/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get("/api/campaigns/").status_code, status.HTTP_403_FORBIDDEN)

        # Recruiter creates segment (alias "py" -> "python", location "chennai").
        self._login(self.rec1.email, "RecPassword!123")
        seg_res = self.client.post(
            "/api/segments/",
            {"name": "Chennai Python", "skills": ["py"], "location": "chennai"},
            format="json",
        )
        self.assertEqual(seg_res.status_code, status.HTTP_201_CREATED, seg_res.data)
        self.assertEqual(seg_res.data["opted_in_count"], 2)
        self.assertEqual(seg_res.data["excluded_opt_out_count"], 1)
        seg_id = seg_res.data["id"]

        # Create campaign -> DRAFT; cannot send before approval.
        camp_res = self.client.post(
            "/api/campaigns/",
            {
                "segmentId": seg_id,
                "jobId": str(self.job.id),
                "name": "Python Alert",
                "subject": "New Python opening in Chennai",
                "body": "We have a new role for you.",
            },
            format="json",
        )
        self.assertEqual(camp_res.status_code, status.HTTP_201_CREATED, camp_res.data)
        self.assertEqual(camp_res.data["status"], "DRAFT")
        camp_id = camp_res.data["id"]

        self.assertEqual(
            self.client.post(f"/api/campaigns/{camp_id}/send/").status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(len(mail.outbox), 0)

        # Another recruiter cannot approve or send.
        self._login(self.rec2.email, "RecPassword!123")
        self.assertEqual(
            self.client.post(f"/api/campaigns/{camp_id}/approve/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Owning recruiter approves.
        self._login(self.rec1.email, "RecPassword!123")
        self.assertEqual(
            self.client.post(f"/api/campaigns/{camp_id}/approve/").status_code,
            status.HTTP_200_OK,
        )

        # Late opt-out AFTER approval -> MUST STILL BE EXCLUDED at send time!
        self._login(self.late_opt_out_user.email, "CandPassword!123")
        opt_out_res = self.client.patch(
            "/api/candidate/profile/",
            {"marketing_opt_in": False},
            format="json",
        )
        self.assertEqual(opt_out_res.status_code, status.HTTP_200_OK)
        self.assertFalse(opt_out_res.data["marketing_opt_in"])

        # Send campaign -> only opt_in_user receives email; both opted-out candidates skipped!
        self._login(self.rec1.email, "RecPassword!123")
        send_res = self.client.post(f"/api/campaigns/{camp_id}/send/")
        self.assertEqual(send_res.status_code, status.HTTP_200_OK, send_res.data)
        self.assertEqual(send_res.data["sent_count"], 1)
        self.assertEqual(send_res.data["skipped_opt_out"], 2)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.opt_in_user.email])

        events = CampaignEvent.objects.filter(campaign_id=camp_id)
        self.assertEqual(events.filter(event_type=CampaignEvent.EventType.SENT).count(), 1)
        self.assertEqual(events.filter(event_type=CampaignEvent.EventType.SKIPPED_OPT_OUT).count(), 2)
