"""Idempotent management command to seed fake demo data for HireFlow."""
from datetime import timedelta
import os
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.matching import calculate_and_save_match
from core.models import (
    AIOutput,
    Application,
    ApplicationStatusHistory,
    Campaign,
    CandidateProfile,
    DuplicateCandidate,
    Interview,
    InterviewFeedback,
    Job,
    RecruiterProfile,
    Segment,
    User,
)
from core.services import sync_job_skills
from core.services_intake import detect_duplicates_for_candidate, sync_candidate_skills


class Command(BaseCommand):
    help = "Seed fake demo records for local development (idempotent; uses @hireflow.demo emails only)."

    def handle(self, *args, **options):
        demo_password = os.getenv("DEMO_SEED_PASSWORD", "DemoPass!2026")

        def ensure_user(email, role, *, is_superuser=False):
            email = email.lower()
            user = User.objects.filter(email=email).first()
            if user:
                return user, False
            if is_superuser:
                user = User.objects.create_superuser(email=email, password=demo_password)
            else:
                user = User.objects.create_user(email=email, password=demo_password, role=role)
            return user, True

        admin, _ = ensure_user("admin@hireflow.demo", User.Role.ADMIN, is_superuser=True)
        rec1, _ = ensure_user("recruiter1@hireflow.demo", User.Role.RECRUITER)
        RecruiterProfile.objects.get_or_create(
            user=rec1, defaults={"full_name": "Priya Menon", "department": "Engineering"}
        )
        rec2, _ = ensure_user("recruiter2@hireflow.demo", User.Role.RECRUITER)
        RecruiterProfile.objects.get_or_create(
            user=rec2, defaults={"full_name": "Arjun Nair", "department": "Data"}
        )

        def ensure_candidate(email, full_name, phone, norm_phone, location, skills, opt_in, source):
            user, _ = ensure_user(email, User.Role.CANDIDATE)
            prof, created = CandidateProfile.objects.get_or_create(
                user=user,
                defaults={
                    "full_name": full_name,
                    "phone": phone,
                    "normalized_phone": norm_phone,
                    "location": location,
                    "marketing_opt_in": opt_in,
                    "source": source,
                },
            )
            if created:
                sync_candidate_skills(prof, skills)
            return prof

        ananya = ensure_candidate(
            "ananya@hireflow.demo", "Ananya Rao", "9876500001", "+919876500001", "Chennai",
            ["python", "django", "postgresql", "rest api"], True, CandidateProfile.Source.SELF_REGISTER,
        )
        vikram = ensure_candidate(
            "vikram@hireflow.demo", "Vikram Kumar", "9876500002", "+919876500002", "Bengaluru",
            ["javascript", "react", "node.js"], True, CandidateProfile.Source.CSV_IMPORT,
        )
        meera = ensure_candidate(
            "meera@hireflow.demo", "Meera Iyer", "9876500003", "+919876500003", "Chennai",
            ["python", "sql"], False, CandidateProfile.Source.CAREER_WEBHOOK,
        )
        vikram_dup = ensure_candidate(
            "vikram.k@hireflow.demo", "Kumar Vikram", "9876500002", "+919876500002", "Bengaluru",
            ["javascript", "react"], False, CandidateProfile.Source.CSV_IMPORT,
        )
        detect_duplicates_for_candidate(vikram_dup)

        today = timezone.localdate()
        job1, j1_created = Job.objects.get_or_create(
            recruiter=rec1,
            title="Junior Python Backend Engineer",
            defaults={
                "location": "Chennai",
                "experience": "0-2 years",
                "description": "Build Django REST APIs, PostgreSQL schemas, and Celery workflows.",
                "status": Job.Status.PUBLISHED,
                "closing_date": today + timedelta(days=30),
            },
        )
        if j1_created:
            sync_job_skills(job1, ["python", "django", "postgresql"], ["redis", "celery"])

        job2, j2_created = Job.objects.get_or_create(
            recruiter=rec1,
            title="Frontend React Developer",
            defaults={
                "location": "Bengaluru",
                "experience": "1-2 years",
                "description": "Build responsive React + Bootstrap dashboards.",
                "status": Job.Status.PUBLISHED,
                "closing_date": today + timedelta(days=21),
            },
        )
        if j2_created:
            sync_job_skills(job2, ["javascript", "react"], ["css"])

        job3, j3_created = Job.objects.get_or_create(
            recruiter=rec2,
            title="Analytics Intern (Draft)",
            defaults={
                "location": "Remote",
                "experience": "Fresher",
                "description": "Draft role for SQL and reporting.",
                "status": Job.Status.DRAFT,
            },
        )
        if j3_created:
            sync_job_skills(job3, ["sql"], ["python"])

        def ensure_app(job, prof, resume_text, target_status, source, parsed_skills):
            app, created = Application.objects.get_or_create(
                job=job,
                candidate=prof,
                defaults={
                    "name": prof.full_name,
                    "email": prof.user.email,
                    "phone": prof.phone,
                    "resume": resume_text,
                    "parsed": {
                        "skills": parsed_skills,
                        "education": ["B.E. Computer Science"],
                        "experience": ["1 year project experience"],
                        "summary": f"Demo parsed summary for {prof.full_name}.",
                    },
                    "parse_status": "OK",
                    "status": target_status,
                    "source": source,
                },
            )
            if created:
                ApplicationStatusHistory.objects.create(
                    application=app,
                    changed_by=prof.user,
                    old_status="",
                    new_status=Application.Status.SUBMITTED,
                    note="Demo application submitted.",
                )
                if target_status != Application.Status.SUBMITTED:
                    ApplicationStatusHistory.objects.create(
                        application=app,
                        changed_by=job.recruiter,
                        old_status=Application.Status.SUBMITTED,
                        new_status=target_status,
                        note="Demo pipeline progression.",
                    )
                calculate_and_save_match(app)
            return app

        app1 = ensure_app(
            job1,
            ananya,
            "Built REST APIs with Python, Django, PostgreSQL, and Redis queues.",
            Application.Status.SHORTLISTED,
            "WEB",
            ["python", "django", "postgresql", "redis"],
        )
        ensure_app(
            job1,
            meera,
            "SQL reporting and Python scripts. No Django experience, no PostgreSQL experience.",
            Application.Status.UNDER_REVIEW,
            "WEBHOOK",
            ["python", "sql"],
        )
        ensure_app(
            job2,
            vikram,
            "Built dashboards with JavaScript, ReactJS, and Node.js. Strong Java knowledge is not applicable.",
            Application.Status.SUBMITTED,
            "CSV",
            ["javascript", "react", "node.js"],
        )

        if not Interview.objects.filter(application=app1).exists():
            iv = Interview.objects.create(
                application=app1,
                round_name="Technical Round 1",
                round_number=1,
                scheduled_at=timezone.now() + timedelta(hours=18),
                duration_minutes=45,
                location_or_link="https://meet.example.demo/hireflow-r1",
                interviewer_name="Priya Menon",
                status=Interview.Status.SCHEDULED,
                created_by=rec1,
            )
            InterviewFeedback.objects.create(
                interview=iv,
                submitted_by=rec1,
                rating=4,
                recommendation=InterviewFeedback.Recommendation.YES,
                strengths="Strong Django fundamentals",
                concerns="Needs more Celery experience",
                notes="Demo feedback note (hidden from candidate).",
            )

        if not AIOutput.objects.filter(application=app1, output_type=AIOutput.OutputType.SHORTLIST).exists():
            AIOutput.objects.create(
                output_type=AIOutput.OutputType.SHORTLIST,
                application=app1,
                job=job1,
                content_json={
                    "to_email": ananya.user.email,
                    "subject": f"Update on your application for {job1.title}",
                    "body": f"Hi {ananya.full_name},\n\nYour application has been shortlisted for review.\n\nBest regards,\nHireFlow Demo Team",
                },
                status=AIOutput.Status.DRAFT,
                created_by=rec1,
            )

        seg, _ = Segment.objects.get_or_create(
            name="Chennai Python Talent",
            created_by=rec1,
            defaults={"skills_json": ["python"], "location": "Chennai"},
        )
        Campaign.objects.get_or_create(
            segment=seg,
            name="Chennai Backend Alert",
            defaults={
                "job": job1,
                "subject": "New Python Backend Opening in Chennai",
                "body": "A new Python + Django role is open in Chennai.",
                "status": Campaign.Status.DRAFT,
                "created_by": rec1,
            },
        )

        self.stdout.write(self.style.SUCCESS("Seeded HireFlow fake demo data successfully."))
        self.stdout.write("Demo accounts (@hireflow.demo only; use DEMO_SEED_PASSWORD to customize):")
        self.stdout.write(f"  ADMIN:      {admin.email}")
        self.stdout.write(f"  RECRUITER1: {rec1.email}")
        self.stdout.write(f"  RECRUITER2: {rec2.email}")
        self.stdout.write(f"  CANDIDATE:  {ananya.user.email} (opted in), {meera.user.email} (opted out)")
        self.stdout.write(f"  Duplicates queued: {DuplicateCandidate.objects.count()}")
