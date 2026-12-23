import os
from unittest.mock import patch
from rest_framework import status
from rest_framework.test import APITestCase

from .matching import ALGORITHM_VERSION, compute_match
from .models import Application, CandidateProfile, Job, JobSkill, MatchResult, User
from .services import sync_job_skills
from .services_intake import sync_candidate_skills
from .tasks import (
    parse_application_resume_task,
    recalculate_application_match_task,
    recalculate_candidate_matches_task,
    recalculate_job_matches_task,
)


class ExplainableMatchingUnitTests(APITestCase):
    def test_java_vs_javascript(self):
        result = compute_match(
            job_skills=[
                {"skill": "java", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "javascript", "importance": "REQUIRED", "weight": 1.0},
            ],
            resume_text="Frontend engineer experienced with JavaScript and modern web apps.",
        )
        by_skill = {r["skill"]: r for r in result["rows"]}
        self.assertFalse(by_skill["java"]["matched"])
        self.assertTrue(by_skill["javascript"]["matched"])
        self.assertEqual(result["score"], 50.0)
        self.assertFalse(result["recommended"])

    def test_c_vs_cpp_and_csharp(self):
        result = compute_match(
            job_skills=[
                {"skill": "c", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "c++", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "c#", "importance": "REQUIRED", "weight": 1.0},
            ],
            resume_text="Systems engineer building low-latency services in C++ and C#/.NET.",
        )
        by_skill = {r["skill"]: r for r in result["rows"]}
        self.assertFalse(by_skill["c"]["matched"])
        self.assertTrue(by_skill["c++"]["matched"])
        self.assertTrue(by_skill["c#"]["matched"])
        self.assertEqual(result["score"], 66.67)
        self.assertTrue(result["recommended"])

    def test_aliases_across_sources(self):
        result = compute_match(
            job_skills=[
                {"skill": "django rest framework", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "react", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "postgresql", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "node.js", "importance": "PREFERRED", "weight": 1.0},
            ],
            candidate_skills=["DRF"],
            parsed_skills=["ReactJS"],
            resume_text="Worked with Postgres databases and NodeJS scripts.",
        )
        by_skill = {r["skill"]: r for r in result["rows"]}
        self.assertEqual(by_skill["django rest framework"]["source"], "candidate_profile")
        self.assertEqual(by_skill["react"]["source"], "parsed_resume")
        self.assertEqual(by_skill["postgresql"]["source"], "resume_text")
        self.assertEqual(by_skill["node.js"]["source"], "resume_text")
        self.assertEqual(result["score"], 100.0)
        self.assertEqual(result["algorithm_version"], ALGORITHM_VERSION)

    def test_negation_ignored_and_contrast_clause_preserved(self):
        resume = (
            "No Python experience, but 3 years of Java development.\n"
            "Without React or Kubernetes experience.\n"
            "SQL: none\n"
            "Strong knowledge of PostgreSQL.\n"
        )
        result = compute_match(
            job_skills=[
                {"skill": "python", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "java", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "react", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "kubernetes", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "sql", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "postgresql", "importance": "PREFERRED", "weight": 1.0},
            ],
            resume_text=resume,
        )
        by_skill = {r["skill"]: r for r in result["rows"]}
        self.assertFalse(by_skill["python"]["matched"])
        self.assertIn("Negated mention ignored", by_skill["python"]["evidence"])
        self.assertTrue(by_skill["java"]["matched"])
        self.assertFalse(by_skill["react"]["matched"])
        self.assertFalse(by_skill["kubernetes"]["matched"])
        self.assertFalse(by_skill["sql"]["matched"])
        self.assertTrue(by_skill["postgresql"]["matched"])
        self.assertEqual(result["score"], 20.0)

    def test_weighted_required_scoring_ignores_preferred(self):
        result = compute_match(
            job_skills=[
                {"skill": "python", "importance": "REQUIRED", "weight": 3.0},
                {"skill": "django", "importance": "REQUIRED", "weight": 1.0},
                {"skill": "redis", "importance": "PREFERRED", "weight": 5.0},
            ],
            resume_text="Experienced Python developer using Redis.",
        )
        self.assertEqual(result["score"], 75.0)
        self.assertTrue(result["recommended"])


class MatchSnapshotsAndCeleryTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.rec1 = User.objects.create_user(email="rec1@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.rec2 = User.objects.create_user(email="rec2@example.com", password="RecPassword!123", role=User.Role.RECRUITER)
        self.cand = User.objects.create_user(email="cand@example.com", password="CandPassword!123", role=User.Role.CANDIDATE)
        self.prof = CandidateProfile.objects.create(user=self.cand, full_name="Dana Dev")
        sync_candidate_skills(self.prof, ["python"])

        self.job = Job.objects.create(recruiter=self.rec1, title="Backend Role", status=Job.Status.PUBLISHED)
        sync_job_skills(self.job, ["python", "django"], ["redis"])

        self.app = Application.objects.create(
            job=self.job,
            candidate=self.prof,
            name="Dana Dev",
            email=self.cand.email,
            resume="Built REST services in Python.",
            parse_status="PENDING",
        )

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post("/api/auth/login/", {"email": email, "password": password}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def test_snapshot_table_parse_task_and_rematch_triggers(self):
        self.assertEqual(MatchResult._meta.db_table, "match_results")

        # 1. parse_application_resume_task saves a MatchResult snapshot automatically.
        parse_application_resume_task(str(self.app.id))
        self.assertEqual(MatchResult.objects.filter(application=self.app).count(), 1)
        snap1 = MatchResult.objects.filter(application=self.app).first()
        self.assertEqual(snap1.score, 50.0)
        self.assertEqual(snap1.algorithm_version, ALGORITHM_VERSION)

        # 2. Updating job skills queues Celery job rematch.
        self._login(self.rec1.email, "RecPassword!123")
        with patch("core.services.recalculate_job_matches_task.delay") as mock_job_delay:
            with self.captureOnCommitCallbacks(execute=True):
                res = self.client.patch(
                    f"/api/jobs/{self.job.id}/",
                    {"required": ["python"]},
                    format="json",
                )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        mock_job_delay.assert_called_once_with(str(self.job.id))

        recalculate_job_matches_task(str(self.job.id))
        latest = MatchResult.objects.filter(application=self.app).first()
        self.assertEqual(latest.score, 100.0)
        self.assertEqual(MatchResult.objects.filter(application=self.app).count(), 2)

        # 3. Updating candidate profile skills queues candidate rematch.
        self._login(self.cand.email, "CandPassword!123")
        with patch("core.tasks.recalculate_candidate_matches_task.delay") as mock_cand_delay:
            prof_res = self.client.patch(
                "/api/candidate/profile/",
                {"skills": ["python", "django"]},
                format="json",
            )
        self.assertEqual(prof_res.status_code, status.HTTP_200_OK)
        mock_cand_delay.assert_called_once_with(str(self.prof.id))
        recalculate_candidate_matches_task(str(self.prof.id))
        self.assertEqual(MatchResult.objects.filter(application=self.app).count(), 3)

        # 4. Manual parsed correction queues application rematch.
        self._login(self.rec1.email, "RecPassword!123")
        with patch("core.services.recalculate_application_match_task.delay") as mock_app_delay:
            with self.captureOnCommitCallbacks(execute=True):
                edit_res = self.client.patch(
                    f"/api/applications/{self.app.id}/parsed/",
                    {"skills": ["python", "django", "redis"], "summary": "Verified"},
                    format="json",
                )
        self.assertEqual(edit_res.status_code, status.HTTP_200_OK)
        mock_app_delay.assert_called_once_with(str(self.app.id))
        recalculate_application_match_task(str(self.app.id))
        self.assertEqual(MatchResult.objects.filter(application=self.app).count(), 4)

        # 5. Direct rematch endpoint permissions & response payload.
        rematch_res = self.client.post(f"/api/applications/{self.app.id}/rematch/")
        self.assertEqual(rematch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(rematch_res.data["match_result"]["score"], 100.0)
        self.assertTrue(rematch_res.data["match_result"]["recommended"])
        self.assertEqual(rematch_res.data["match_result"]["algorithm_version"], ALGORITHM_VERSION)

        self._login(self.rec2.email, "RecPassword!123")
        self.assertEqual(
            self.client.post(f"/api/applications/{self.app.id}/rematch/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self._login(self.cand.email, "CandPassword!123")
        self.assertEqual(
            self.client.post(f"/api/applications/{self.app.id}/rematch/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
