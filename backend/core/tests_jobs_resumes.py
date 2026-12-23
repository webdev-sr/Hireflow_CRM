from datetime import timedelta
import io
import os
from pathlib import Path
import tempfile
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import (
    Application,
    ApplicationStatusHistory,
    CandidateProfile,
    CandidateSkill,
    Job,
    JobSkill,
    Resume,
    Skill,
    User,
)
from .resume_upload import DOCX_MIME, PDF_MIME
from .services import sync_job_skills


def _make_pdf_bytes(text: str) -> bytes:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _make_docx_bytes(text: str) -> bytes:
    from docx import Document

    buf = io.BytesIO()
    doc = Document()
    doc.add_paragraph(text)
    doc.save(buf)
    return buf.getvalue()


class JobsApplicationsResumesTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.override = override_settings(PROTECTED_MEDIA_ROOT=Path(self.tmpdir.name))
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.admin = User.objects.create_superuser(email="admin@example.com", password="AdminPassword!123")
        self.rec1 = User.objects.create_user(email="rec1@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.rec2 = User.objects.create_user(email="rec2@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.cand1 = User.objects.create_user(email="cand1@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.prof1 = CandidateProfile.objects.create(user=self.cand1, full_name="Alice Dev")
        self.cand2 = User.objects.create_user(email="cand2@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.prof2 = CandidateProfile.objects.create(user=self.cand2, full_name="Bob Dev")

        today = timezone.localdate()
        self.job_open = Job.objects.create(
            recruiter=self.rec1,
            title="Open Role",
            status=Job.Status.PUBLISHED,
            closing_date=today + timedelta(days=10),
        )
        sync_job_skills(self.job_open, ["python", "drf"], ["redis", "python"])

        self.job_draft = Job.objects.create(recruiter=self.rec1, title="Draft Role", status=Job.Status.DRAFT)
        sync_job_skills(self.job_draft, ["sql"])

        self.job_closed = Job.objects.create(recruiter=self.rec1, title="Closed Role", status=Job.Status.CLOSED)
        sync_job_skills(self.job_closed, ["react"])

        self.job_expired = Job.objects.create(
            recruiter=self.rec1,
            title="Expired Role",
            status=Job.Status.PUBLISHED,
            closing_date=today - timedelta(days=1),
        )
        sync_job_skills(self.job_expired, ["django"])

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post("/api/auth/login/", {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_skill_tables_and_job_state_visibility(self):
        self.assertEqual(Skill._meta.db_table, "skills")
        self.assertEqual(CandidateSkill._meta.db_table, "candidate_skills")
        self.assertEqual(JobSkill._meta.db_table, "job_skills")
        self.assertEqual(Resume._meta.db_table, "resumes")
        self.assertEqual(ApplicationStatusHistory._meta.db_table, "application_status_history")

        # "drf" normalized to "django rest framework", duplicate "python" skipped from preferred.
        req = list(
            self.job_open.job_skills.filter(importance=JobSkill.Importance.REQUIRED)
            .select_related("skill")
            .values_list("skill__normalized_name", flat=True)
        )
        pref = list(
            self.job_open.job_skills.filter(importance=JobSkill.Importance.PREFERRED)
            .select_related("skill")
            .values_list("skill__normalized_name", flat=True)
        )
        self.assertEqual(sorted(req), ["django rest framework", "python"])
        self.assertEqual(pref, ["redis"])

        # Candidate only sees open published non-expired job.
        self._login(self.cand1.email, "CandPassword!123")
        jobs_res = self.client.get("/api/jobs/")
        self.assertEqual(jobs_res.status_code, status.HTTP_200_OK)
        self.assertEqual([j["id"] for j in jobs_res.data], [str(self.job_open.id)])

        # Candidate cannot apply to draft, closed, or expired jobs.
        for blocked_job in (self.job_draft, self.job_closed, self.job_expired):
            res = self.client.post(
                "/api/applications/",
                {"jobId": str(blocked_job.id), "resume": "Python developer"},
                format="json",
            )
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST, blocked_job.title)

        # Recruiter 2 cannot publish/update Recruiter 1's draft job.
        self._login(self.rec2.email, "RecPassword!123")
        self.assertEqual(
            self.client.patch(
                f"/api/jobs/{self.job_draft.id}/",
                {"status": "PUBLISHED"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_resume_upload_validation_rejects_invalid_files(self):
        self._login(self.cand1.email, "CandPassword!123")

        # Wrong extension
        txt = SimpleUploadedFile("cv.txt", b"hello", content_type="text/plain")
        self.assertEqual(self.client.post("/api/resumes/", {"file": txt}, format="multipart").status_code, 400)

        # Spoofed MIME type
        wrong_mime = SimpleUploadedFile("cv.pdf", _make_pdf_bytes("hi"), content_type="text/plain")
        self.assertEqual(self.client.post("/api/resumes/", {"file": wrong_mime}, format="multipart").status_code, 400)

        # Bad PDF magic bytes
        fake_pdf = SimpleUploadedFile("fake.pdf", b"not actually a pdf", content_type=PDF_MIME)
        self.assertEqual(self.client.post("/api/resumes/", {"file": fake_pdf}, format="multipart").status_code, 400)

        # Fake DOCX (zip missing word/document.xml)
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as zf:
            zf.writestr("hello.txt", "not a docx")
        fake_docx = SimpleUploadedFile("fake.docx", zip_buf.getvalue(), content_type=DOCX_MIME)
        self.assertEqual(self.client.post("/api/resumes/", {"file": fake_docx}, format="multipart").status_code, 400)

        # Over 5 MB
        big = SimpleUploadedFile("big.pdf", b"%PDF-" + (b"0" * (5 * 1024 * 1024 + 10)), content_type=PDF_MIME)
        self.assertEqual(self.client.post("/api/resumes/", {"file": big}, format="multipart").status_code, 400)

        # Recruiter cannot upload candidate resume
        self._login(self.rec1.email, "RecPassword!123")
        good_pdf = SimpleUploadedFile("cv.pdf", _make_pdf_bytes("Python Django SQL"), content_type=PDF_MIME)
        self.assertEqual(
            self.client.post("/api/resumes/", {"file": good_pdf}, format="multipart").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_valid_pdf_docx_upload_extraction_transaction_and_permissions(self):
        self._login(self.cand1.email, "CandPassword!123")

        pdf_file = SimpleUploadedFile("alice_resume.pdf", _make_pdf_bytes("Python Django SQL developer"), content_type=PDF_MIME)
        pdf_res = self.client.post("/api/resumes/", {"file": pdf_file}, format="multipart")
        self.assertEqual(pdf_res.status_code, status.HTTP_201_CREATED, pdf_res.data)
        self.assertIn("Python", pdf_res.data["extracted_text"])
        self.assertNotIn("file_path", pdf_res.data)
        pdf_id = pdf_res.data["id"]

        docx_file = SimpleUploadedFile("alice_cv.docx", _make_docx_bytes("Experienced in React and DRF"), content_type=DOCX_MIME)
        docx_res = self.client.post("/api/resumes/", {"file": docx_file}, format="multipart")
        self.assertEqual(docx_res.status_code, status.HTTP_201_CREATED, docx_res.data)
        self.assertIn("React", docx_res.data["extracted_text"])

        # Stored inside protected root outside public static paths.
        stored = Resume.objects.get(pk=pdf_id)
        self.assertTrue((Path(self.tmpdir.name) / stored.file_path).exists())

        # Apply with uploaded resumeId -> creates Application + initial status history row atomically.
        apply_res = self.client.post(
            "/api/applications/",
            {"jobId": str(self.job_open.id), "resumeId": pdf_id},
            format="json",
        )
        self.assertEqual(apply_res.status_code, status.HTTP_201_CREATED, apply_res.data)
        app_id = apply_res.data["id"]
        self.assertEqual(apply_res.data["resumeId"], pdf_id)
        self.assertEqual(len(apply_res.data["status_history"]), 1)
        self.assertEqual(apply_res.data["status_history"][0]["new_status"], "SUBMITTED")
        self.assertEqual(apply_res.data["status_history"][0]["old_status"], "")

        # Duplicate application returns 409.
        dup_res = self.client.post(
            "/api/applications/",
            {"jobId": str(self.job_open.id), "resumeId": pdf_id},
            format="json",
        )
        self.assertEqual(dup_res.status_code, status.HTTP_409_CONFLICT)

        # History rows are immutable.
        history_row = ApplicationStatusHistory.objects.get(application_id=app_id)
        history_row.note = "tampered"
        with self.assertRaises(ValueError):
            history_row.save()

        # Candidate 2 cannot use Candidate 1's resume or download it.
        self._login(self.cand2.email, "CandPassword!123")
        self.assertEqual(
            self.client.get(f"/api/resumes/{pdf_id}/download/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                "/api/applications/",
                {"jobId": str(self.job_open.id), "resumeId": pdf_id},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Unrelated recruiter cannot download it.
        self._login(self.rec2.email, "RecPassword!123")
        self.assertEqual(
            self.client.get(f"/api/resumes/{pdf_id}/download/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Owning recruiter can download it and updating status appends history row.
        self._login(self.rec1.email, "RecPassword!123")
        dl_res = self.client.get(f"/api/resumes/{pdf_id}/download/")
        self.assertEqual(dl_res.status_code, status.HTTP_200_OK)
        self.assertEqual(dl_res["Content-Type"], PDF_MIME)
        dl_res.close()

        patch_res = self.client.patch(
            f"/api/applications/{app_id}/status/",
            {"status": "SHORTLISTED"},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(patch_res.data["status_history"]), 2)
        self.assertEqual(patch_res.data["status_history"][1]["old_status"], "SUBMITTED")
        self.assertEqual(patch_res.data["status_history"][1]["new_status"], "SHORTLISTED")
