import os
from django.core.management import call_command
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase
from .models import Application, CandidateProfile, Job, RecruiterProfile, User
from .services import sync_job_skills


class AuthAndPermissionsTests(APITestCase):
    def setUp(self):
        os.environ["LLM_MODE"] = "mock"
        self.admin = User.objects.create_superuser(
            email="Admin@Example.com",
            password="AdminPassword!123",
        )
        self.recruiter1 = User.objects.create_user(
            email="rec1@example.com",
            password="RecPassword!123",
            role=User.Role.RECRUITER,
        )
        RecruiterProfile.objects.create(user=self.recruiter1, full_name="Recruiter One", department="Eng")

        self.recruiter2 = User.objects.create_user(
            email="rec2@example.com",
            password="RecPassword!123",
            role=User.Role.RECRUITER,
        )
        RecruiterProfile.objects.create(user=self.recruiter2, full_name="Recruiter Two", department="Data")

        self.candidate1 = User.objects.create_user(
            email="cand1@example.com",
            password="CandPassword!123",
            role=User.Role.CANDIDATE,
        )
        self.cand1_profile = CandidateProfile.objects.create(
            user=self.candidate1, full_name="Candidate One", phone="9999900001"
        )

        self.candidate2 = User.objects.create_user(
            email="cand2@example.com",
            password="CandPassword!123",
            role=User.Role.CANDIDATE,
        )
        self.cand2_profile = CandidateProfile.objects.create(
            user=self.candidate2, full_name="Candidate Two", phone="9999900002"
        )

        self.job1 = Job.objects.create(
            recruiter=self.recruiter1,
            title="Python Engineer",
            location="Chennai",
            experience="1-2 years",
            description="Build Django REST APIs with Python and SQL.",
            status=Job.Status.PUBLISHED,
        )
        sync_job_skills(self.job1, ["python", "django", "sql"], ["redis"])
        self.job2 = Job.objects.create(
            recruiter=self.recruiter2,
            title="Data Analyst",
            location="Bengaluru",
            status=Job.Status.PUBLISHED,
        )
        sync_job_skills(self.job2, ["sql", "excel"], [])

        self.app1 = Application.objects.create(
            job=self.job1,
            candidate=self.cand1_profile,
            name="Candidate One",
            email=self.candidate1.email,
            phone="9999900001",
            resume="Experienced in Python, Django, and SQL.",
            parsed={"skills": [], "education": [], "experience": [], "summary": "Mock summary 1"},
            parse_status="OK",
        )
        self.app2 = Application.objects.create(
            job=self.job2,
            candidate=self.cand2_profile,
            name="Candidate Two",
            email=self.candidate2.email,
            phone="9999900002",
            resume="Strong SQL and Excel reporting experience.",
            parsed={"skills": [], "education": [], "experience": [], "summary": "Mock summary 2"},
            parse_status="OK",
        )

    def _login(self, email, password):
        from django.core.cache import cache
        cache.clear()
        res = self.client.post(
            "/api/auth/login/",
            {"email": email, "password": password},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        return res.data

    def _auth(self, access_token):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access_token}")

    def test_custom_user_lowercase_and_superuser_is_admin(self):
        self.assertEqual(self.admin.email, "admin@example.com")
        self.assertEqual(self.admin.role, User.Role.ADMIN)
        self.assertTrue(self.admin.is_staff)
        self.assertTrue(self.admin.is_superuser)
        self.assertEqual(User._meta.db_table, "users")
        self.assertEqual(CandidateProfile._meta.db_table, "candidate_profiles")
        self.assertEqual(RecruiterProfile._meta.db_table, "recruiter_profiles")
        self.assertEqual(Job._meta.db_table, "jobs")
        self.assertEqual(Application._meta.db_table, "applications")

    def test_createsuperuser_command_sets_admin_role(self):
        call_command(
            "createsuperuser",
            "--noinput",
            "--email",
            "RootAdmin@Example.com",
        )
        created = User.objects.get(email="rootadmin@example.com")
        self.assertEqual(created.role, User.Role.ADMIN)
        self.assertTrue(created.is_superuser)
        self.assertTrue(created.is_staff)

    def test_public_register_always_creates_candidate(self):
        res = self.client.post(
            "/api/auth/register/",
            {
                "email": "NewUser@Example.COM",
                "password": "SafePassword!456",
                "full_name": "New Candidate",
                "role": "ADMIN",
                "is_staff": True,
                "is_superuser": True,
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        user = User.objects.get(email="newuser@example.com")
        self.assertEqual(user.role, User.Role.CANDIDATE)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(CandidateProfile.objects.filter(user=user).exists())
        self.assertIn("access", res.data)
        self.assertIn("refresh", res.data)

    def test_login_and_token_refresh_rotation(self):
        tokens = self._login("CAND1@EXAMPLE.COM", "CandPassword!123")
        self.assertEqual(tokens["user"]["email"], "cand1@example.com")

        self._auth(tokens["access"])
        me_res = self.client.get("/api/auth/me/")
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertEqual(me_res.data["role"], User.Role.CANDIDATE)

        refresh_res = self.client.post(
            "/api/auth/refresh/",
            {"refresh": tokens["refresh"]},
            format="json",
        )
        self.assertEqual(refresh_res.status_code, status.HTTP_200_OK)
        self.assertIn("access", refresh_res.data)
        self.assertIn("refresh", refresh_res.data)

        # Rotated old refresh token is blacklisted.
        reuse_res = self.client.post(
            "/api/auth/refresh/",
            {"refresh": tokens["refresh"]},
            format="json",
        )
        self.assertEqual(reuse_res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unauthenticated_requests_rejected(self):
        for method, url in [
            ("get", "/api/auth/me/"),
            ("get", "/api/jobs/"),
            ("post", "/api/jobs/"),
            ("get", "/api/applications/"),
            ("post", "/api/applications/"),
            ("get", f"/api/applications/{self.app1.id}/"),
            ("patch", f"/api/applications/{self.app1.id}/status/"),
            ("get", "/api/admin/recruiters/"),
        ]:
            res = getattr(self.client, method)(url)
            self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED, f"{method} {url}")

    def test_candidate_cannot_read_other_candidate_application(self):
        tokens = self._login(self.candidate1.email, "CandPassword!123")
        self._auth(tokens["access"])

        list_res = self.client.get("/api/applications/")
        self.assertEqual(list_res.status_code, status.HTTP_200_OK)
        self.assertEqual([a["id"] for a in list_res.data], [str(self.app1.id)])

        own_res = self.client.get(f"/api/applications/{self.app1.id}/")
        self.assertEqual(own_res.status_code, status.HTTP_200_OK)

        other_res = self.client.get(f"/api/applications/{self.app2.id}/")
        self.assertEqual(other_res.status_code, status.HTTP_403_FORBIDDEN)

    def test_candidate_blocked_from_recruiter_and_admin_apis(self):
        tokens = self._login(self.candidate1.email, "CandPassword!123")
        self._auth(tokens["access"])

        self.assertEqual(
            self.client.post(
                "/api/jobs/",
                {"title": "Blocked", "required": ["python"]},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/applications/{self.app1.id}/status/",
                {"status": "SHORTLISTED"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get("/api/admin/recruiters/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                "/api/admin/recruiters/",
                {"email": "x@example.com", "password": "SafePassword!456"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_application_uses_logged_in_user_not_request_body(self):
        tokens = self._login(self.candidate1.email, "CandPassword!123")
        self._auth(tokens["access"])

        res = self.client.post(
            "/api/applications/",
            {
                "jobId": str(self.job2.id),
                "name": "Candidate One",
                "email": "spoofed@example.com",
                "candidate": str(self.cand2_profile.id),
                "phone": "9999900001",
                "resume": "Python, SQL, and Excel dashboard work.",
            },
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(res.data["email"], self.candidate1.email)
        self.assertEqual(res.data["candidateId"], str(self.cand1_profile.id))
        self.assertEqual(res.data["parse_status"], "PENDING")
        self.assertIsNone(res.data["parsed"])

        # Duplicate application for same job returns 409.
        dup = self.client.post(
            "/api/applications/",
            {"jobId": str(self.job2.id), "resume": "Second attempt"},
            format="json",
        )
        self.assertEqual(dup.status_code, status.HTTP_409_CONFLICT)

    def test_recruiter_scope_and_hr_review_workflow(self):
        tokens = self._login(self.recruiter1.email, "RecPassword!123")
        self._auth(tokens["access"])

        # Sees only own jobs and own applicants.
        jobs_res = self.client.get("/api/jobs/")
        self.assertEqual([j["id"] for j in jobs_res.data], [str(self.job1.id)])

        apps_res = self.client.get("/api/applications/")
        self.assertEqual([a["id"] for a in apps_res.data], [str(self.app1.id)])

        # Cannot access or update another recruiter's applicant.
        self.assertEqual(
            self.client.get(f"/api/applications/{self.app2.id}/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/applications/{self.app2.id}/status/",
                {"status": "SHORTLISTED"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Cannot access admin recruiter endpoints or apply as a candidate.
        self.assertEqual(
            self.client.get("/api/admin/recruiters/").status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                "/api/applications/",
                {"jobId": str(self.job1.id), "resume": "Recruiter trying to apply"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Existing job posting + HR review shortlist workflow works for logged-in recruiter.
        new_job = self.client.post(
            "/api/jobs/",
            {
                "title": "Backend Intern",
                "location": "Remote",
                "experience": "Fresher",
                "description": "Python and Django internship.",
                "required": ["python", "django"],
                "preferred": ["git"],
            },
            format="json",
        )
        self.assertEqual(new_job.status_code, status.HTTP_201_CREATED, new_job.data)
        self.assertEqual(new_job.data["recruiterId"], str(self.recruiter1.id))

        shortlist_res = self.client.patch(
            f"/api/applications/{self.app1.id}/status/",
            {"status": "SHORTLISTED"},
            format="json",
        )
        self.assertEqual(shortlist_res.status_code, status.HTTP_200_OK)
        self.assertEqual(shortlist_res.data["status"], "SHORTLISTED")

        review_res = self.client.patch(
            f"/api/applications/{self.app1.id}/status/",
            {"status": "UNDER_REVIEW"},
            format="json",
        )
        self.assertEqual(review_res.status_code, status.HTTP_200_OK)
        self.assertEqual(review_res.data["status"], "UNDER_REVIEW")

        bad_res = self.client.patch(
            f"/api/applications/{self.app1.id}/status/",
            {"status": "HIRED"},
            format="json",
        )
        self.assertEqual(bad_res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_creates_and_deactivates_recruiter(self):
        admin_tokens = self._login(self.admin.email, "AdminPassword!123")
        self._auth(admin_tokens["access"])

        create_res = self.client.post(
            "/api/admin/recruiters/",
            {
                "email": "NewRec@Example.com",
                "password": "RecPassword!789",
                "full_name": "New Recruiter",
                "department": "Product",
            },
            format="json",
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED, create_res.data)
        rec_id = create_res.data["id"]
        self.assertEqual(create_res.data["role"], User.Role.RECRUITER)
        self.assertEqual(create_res.data["email"], "newrec@example.com")

        # Recruiter can log in while active.
        rec_tokens = self._login("newrec@example.com", "RecPassword!789")

        # Admin deactivates recruiter.
        self._auth(admin_tokens["access"])
        deactivate_res = self.client.patch(
            f"/api/admin/recruiters/{rec_id}/",
            {"is_active": False},
            format="json",
        )
        self.assertEqual(deactivate_res.status_code, status.HTTP_200_OK)
        self.assertFalse(deactivate_res.data["is_active"])

        # Existing access token, refresh token, and login are all rejected.
        self._auth(rec_tokens["access"])
        self.assertEqual(self.client.get("/api/auth/me/").status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.credentials()
        self.assertEqual(
            self.client.post("/api/auth/refresh/", {"refresh": rec_tokens["refresh"]}, format="json").status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/login/",
                {"email": "newrec@example.com", "password": "RecPassword!789"},
                format="json",
            ).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
