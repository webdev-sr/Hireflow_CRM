import hashlib
import hmac
import json
import os
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .models import CandidateProfile, DuplicateCandidate, User, WebhookEvent
from .normalization import normalize_email, normalize_name, normalize_phone, normalize_skills
from .services_intake import sync_candidate_skills

TEST_WEBHOOK_SECRET = "test-webhook-secret-value-123456"


def _sign(body: bytes, secret: str = TEST_WEBHOOK_SECRET, prefix: bool = True) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}" if prefix else digest


class NormalizationTests(APITestCase):
    def test_email_name_phone_and_skills_normalization(self):
        self.assertEqual(normalize_email("  Rahul.Kumar@GMAIL.com "), "rahul.kumar@gmail.com")
        self.assertEqual(normalize_name("  rahul   KUMAR  "), "Rahul Kumar")
        self.assertEqual(normalize_phone("98765 43210"), "+919876543210")
        self.assertEqual(normalize_phone("09876543210"), "+919876543210")
        self.assertEqual(normalize_phone("91-98765-43210"), "+919876543210")
        self.assertEqual(normalize_phone("+1 (415) 555-1234"), "+14155551234")
        self.assertEqual(normalize_phone(""), "")
        with self.assertRaises(ValueError):
            normalize_phone("not-a-phone")
        with self.assertRaises(ValueError):
            normalize_phone("12345")

        self.assertEqual(
            normalize_skills("JS, ReactJS, node, DRF, postgres, javascript, Py, rest apis"),
            ["javascript", "react", "node.js", "django rest framework", "postgresql", "python", "rest api"],
        )


@override_settings(CAREER_WEBHOOK_SECRET=TEST_WEBHOOK_SECRET)
class CandidateIntakeAndQualityTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.admin = User.objects.create_superuser(
            email="admin@example.com", password="AdminPassword!123"
        )
        self.recruiter = User.objects.create_user(
            email="rec@example.com",
            password="RecPassword!123",
            role=User.Role.RECRUITER,
        )
        self.candidate = User.objects.create_user(
            email="rahul@example.com",
            password="CandPassword!123",
            role=User.Role.CANDIDATE,
        )
        self.profile = CandidateProfile.objects.create(
            user=self.candidate,
            full_name="Rahul Kumar",
            phone="9876543210",
            normalized_phone="+919876543210",
            location="Chennai",
        )
        sync_candidate_skills(self.profile, ["python", "django"])

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post("/api/auth/login/", {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_candidate_profile_update_normalizes_and_blocks_other_roles(self):
        self._login(self.candidate.email, "CandPassword!123")
        res = self.client.patch(
            "/api/candidate/profile/",
            {
                "full_name": "  rahul   kumar ",
                "phone": "098765-43210",
                "location": "  Bengaluru  ",
                "skills": "JS, React.js, DRF, Postgres, js",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["full_name"], "Rahul Kumar")
        self.assertEqual(res.data["normalized_phone"], "+919876543210")
        self.assertEqual(res.data["location"], "Bengaluru")
        self.assertEqual(res.data["skills"], ["javascript", "react", "django rest framework", "postgresql"])

        # Recruiter cannot access candidate profile endpoint.
        self._login(self.recruiter.email, "RecPassword!123")
        self.assertEqual(self.client.get("/api/candidate/profile/").status_code, status.HTTP_403_FORBIDDEN)

    def test_csv_import_handles_bad_rows_and_flags_duplicates(self):
        self._login(self.recruiter.email, "RecPassword!123")
        csv_text = "\n".join([
            "email,name,phone,location,skills",
            "anita@example.com,  anita   sharma ,9988776655,Pune,\"JS, ReactJS, Py\"",
            "not-an-email,Bad Email,9988776644,Mumbai,Python",
            "badphone@example.com,Bad Phone,abc123,Delhi,SQL",
            "RAHUL@example.com,Duplicate Email,9876543210,Chennai,Python",
            "rahul.k@example.com,Rahul Kumar,98765 43210,Chennai,\"DRF, Postgres\"",
            "kumar.r@example.com,Kumar Rahul,9123456789,Hyderabad,SQL",
        ])
        upload = SimpleUploadedFile("candidates.csv", csv_text.encode("utf-8"), content_type="text/csv")
        res = self.client.post("/api/intake/csv/", {"file": upload}, format="multipart")
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data["total_rows"], 6)
        self.assertEqual(res.data["created_count"], 3)
        self.assertEqual(res.data["failed_count"], 3)
        self.assertEqual(len(res.data["errors"]), 3)
        self.assertGreaterEqual(res.data["duplicate_flags_created"], 2)

        anita = CandidateProfile.objects.get(user__email="anita@example.com")
        self.assertEqual(anita.full_name, "Anita Sharma")
        self.assertEqual(anita.normalized_phone, "+919988776655")
        self.assertEqual(
            sorted(anita.candidate_skills.select_related("skill").values_list("skill__normalized_name", flat=True)),
            ["javascript", "python", "react"],
        )
        self.assertEqual(anita.source, CandidateProfile.Source.CSV_IMPORT)

        # Exact phone match (rahul.k) and fuzzy name match (kumar.r) both flagged, none deleted.
        self.assertTrue(CandidateProfile.objects.filter(user__email="rahul@example.com").exists())
        self.assertTrue(CandidateProfile.objects.filter(user__email="rahul.k@example.com").exists())
        self.assertTrue(CandidateProfile.objects.filter(user__email="kumar.r@example.com").exists())
        all_dups = list(DuplicateCandidate.objects.all())
        self.assertTrue(any("normalized_phone" in d.matched_fields for d in all_dups))
        self.assertTrue(any("full_name" in d.matched_fields for d in all_dups))

        # Candidate cannot upload CSV.
        self._login(self.candidate.email, "CandPassword!123")
        upload2 = SimpleUploadedFile("x.csv", b"email\nx@example.com\n", content_type="text/csv")
        self.assertEqual(
            self.client.post("/api/intake/csv/", {"file": upload2}, format="multipart").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_career_webhook_signature_and_idempotency(self):
        payload = {
            "email": " Priya.R@Example.COM ",
            "full_name": "priya   rao",
            "phone": "09876543210",
            "location": "Kochi",
            "skills": "JS, NodeJS, postgres",
        }
        raw_body = json.dumps(payload).encode("utf-8")

        # 1. Invalid signature is rejected and logged.
        bad_res = self.client.post(
            "/api/webhooks/career-page/",
            data=raw_body,
            content_type="application/json",
            HTTP_X_SIGNATURE="sha256=deadbeef",
            HTTP_X_IDEMPOTENCY_KEY="evt-bad-1",
        )
        self.assertEqual(bad_res.status_code, status.HTTP_401_UNAUTHORIZED)
        rejected_evt = WebhookEvent.objects.get(status=WebhookEvent.Status.REJECTED)
        self.assertFalse(rejected_evt.signature_valid)
        self.assertFalse(User.objects.filter(email="priya.r@example.com").exists())

        # 2. Valid signature creates normalized candidate and flags phone duplicate with Rahul.
        ok_res = self.client.post(
            "/api/webhooks/career-page/",
            data=raw_body,
            content_type="application/json",
            HTTP_X_SIGNATURE=_sign(raw_body),
            HTTP_X_IDEMPOTENCY_KEY="evt-ok-1",
        )
        self.assertEqual(ok_res.status_code, status.HTTP_201_CREATED, ok_res.data)
        self.assertEqual(ok_res.data["status"], "processed")
        self.assertEqual(ok_res.data["duplicate_flags_created"], 1)
        priya = CandidateProfile.objects.get(user__email="priya.r@example.com")
        self.assertEqual(priya.full_name, "Priya Rao")
        self.assertEqual(priya.normalized_phone, "+919876543210")
        self.assertEqual(
            sorted(priya.candidate_skills.select_related("skill").values_list("skill__normalized_name", flat=True)),
            ["javascript", "node.js", "postgresql"],
        )
        self.assertEqual(priya.source, CandidateProfile.Source.CAREER_WEBHOOK)

        # 3. Repeated delivery with same idempotency key is ignored safely.
        repeat_res = self.client.post(
            "/api/webhooks/career-page/",
            data=raw_body,
            content_type="application/json",
            HTTP_X_SIGNATURE=_sign(raw_body, prefix=False),
            HTTP_X_IDEMPOTENCY_KEY="evt-ok-1",
        )
        self.assertEqual(repeat_res.status_code, status.HTTP_200_OK)
        self.assertEqual(repeat_res.data["status"], "duplicate_ignored")
        self.assertEqual(WebhookEvent.objects.filter(idempotency_key="evt-ok-1").count(), 1)
        self.assertEqual(CandidateProfile.objects.filter(user__email="priya.r@example.com").count(), 1)

    @override_settings(CAREER_WEBHOOK_SECRET="")
    def test_career_webhook_fails_closed_when_secret_missing(self):
        raw_body = json.dumps({"email": "a@example.com"}).encode("utf-8")
        res = self.client.post(
            "/api/webhooks/career-page/",
            data=raw_body,
            content_type="application/json",
            HTTP_X_SIGNATURE="sha256=abc",
            HTTP_X_IDEMPOTENCY_KEY="evt-nosecret",
        )
        self.assertEqual(res.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)

    def test_admin_duplicate_review_queue_and_permissions(self):
        # Create a second candidate with exact same normalized phone.
        other_user = User.objects.create_user(
            email="rahul2@example.com", password="CandPassword!123", role=User.Role.CANDIDATE
        )
        other_profile = CandidateProfile.objects.create(
            user=other_user, full_name="Rahul K", phone="+919876543210", normalized_phone="+919876543210"
        )
        from .services_intake import detect_duplicates_for_candidate
        created = detect_duplicates_for_candidate(other_profile)
        self.assertEqual(len(created), 1)
        dup_id = created[0].id

        # Candidate & recruiter blocked.
        self._login(self.candidate.email, "CandPassword!123")
        self.assertEqual(self.client.get("/api/admin/duplicates/").status_code, status.HTTP_403_FORBIDDEN)
        self._login(self.recruiter.email, "RecPassword!123")
        self.assertEqual(self.client.get("/api/admin/duplicates/").status_code, status.HTTP_403_FORBIDDEN)

        # Admin reviews duplicate; neither candidate is deleted.
        self._login(self.admin.email, "AdminPassword!123")
        list_res = self.client.get("/api/admin/duplicates/?status=PENDING")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_res.data), 1)

        review_res = self.client.patch(
            f"/api/admin/duplicates/{dup_id}/",
            {"review_status": "CONFIRMED_DUPLICATE"},
            format="json",
        )
        self.assertEqual(review_res.status_code, status.HTTP_200_OK)
        self.assertEqual(review_res.data["review_status"], "CONFIRMED_DUPLICATE")
        self.assertEqual(review_res.data["reviewed_by_email"], self.admin.email)
        self.assertIsNotNone(review_res.data["reviewed_at"])
        self.assertTrue(CandidateProfile.objects.filter(id=self.profile.id).exists())
        self.assertTrue(CandidateProfile.objects.filter(id=other_profile.id).exists())
