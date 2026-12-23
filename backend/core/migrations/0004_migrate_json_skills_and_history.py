"""Data migration: move legacy JSON skill lists into normalized tables and backfill history."""
import re
from django.db import migrations

ALIASES = {
    "js": "javascript",
    "ecmascript": "javascript",
    "ts": "typescript",
    "py": "python",
    "python3": "python",
    "react.js": "react",
    "reactjs": "react",
    "node": "node.js",
    "nodejs": "node.js",
    "drf": "django rest framework",
    "django-rest-framework": "django rest framework",
    "postgres": "postgresql",
    "psql": "postgresql",
    "my sql": "mysql",
    "rest apis": "rest api",
    "restful api": "rest api",
    "restful apis": "rest api",
    "html5": "html",
    "css3": "css",
    "k8s": "kubernetes",
    "gcp": "google cloud",
    "google cloud platform": "google cloud",
    "ml": "machine learning",
    "ai": "artificial intelligence",
    "cpp": "c++",
    "csharp": "c#",
}


def _norm(raw):
    cleaned = re.sub(r"\s+", " ", str(raw or "").strip().lower())
    return ALIASES.get(cleaned, cleaned)


def forwards(apps, schema_editor):
    Skill = apps.get_model("core", "Skill")
    CandidateProfile = apps.get_model("core", "CandidateProfile")
    CandidateSkill = apps.get_model("core", "CandidateSkill")
    Job = apps.get_model("core", "Job")
    JobSkill = apps.get_model("core", "JobSkill")
    Application = apps.get_model("core", "Application")
    ApplicationStatusHistory = apps.get_model("core", "ApplicationStatusHistory")

    def get_skill(raw_name):
        norm = _norm(raw_name)
        if not norm:
            return None
        skill, _ = Skill.objects.get_or_create(
            normalized_name=norm,
            defaults={"name": norm},
        )
        return skill

    for profile in CandidateProfile.objects.all():
        for raw_skill in profile.skills or []:
            skill = get_skill(raw_skill)
            if skill:
                CandidateSkill.objects.get_or_create(
                    candidate=profile,
                    skill=skill,
                    defaults={"source": "PROFILE"},
                )

    for job in Job.objects.all():
        seen = set()
        for raw_skill in job.required or []:
            skill = get_skill(raw_skill)
            if skill and skill.id not in seen:
                seen.add(skill.id)
                JobSkill.objects.get_or_create(
                    job=job,
                    skill=skill,
                    defaults={"importance": "REQUIRED", "weight": 1.0},
                )
        for raw_skill in job.preferred or []:
            skill = get_skill(raw_skill)
            if skill and skill.id not in seen:
                seen.add(skill.id)
                JobSkill.objects.get_or_create(
                    job=job,
                    skill=skill,
                    defaults={"importance": "PREFERRED", "weight": 1.0},
                )
        if job.status == "DRAFT":
            job.status = "PUBLISHED"
            job.save(update_fields=["status"])

    for app in Application.objects.all():
        if not ApplicationStatusHistory.objects.filter(application=app).exists():
            ApplicationStatusHistory.objects.create(
                application=app,
                changed_by=None,
                old_status="",
                new_status=app.status,
                note="Backfilled initial status history.",
            )


def backwards(apps, schema_editor):
    CandidateProfile = apps.get_model("core", "CandidateProfile")
    CandidateSkill = apps.get_model("core", "CandidateSkill")
    Job = apps.get_model("core", "Job")
    JobSkill = apps.get_model("core", "JobSkill")

    for profile in CandidateProfile.objects.all():
        skills = list(
            CandidateSkill.objects.filter(candidate=profile)
            .select_related("skill")
            .values_list("skill__normalized_name", flat=True)
        )
        profile.skills = skills
        profile.save(update_fields=["skills"])

    for job in Job.objects.all():
        links = JobSkill.objects.filter(job=job).select_related("skill")
        job.required = [l.skill.normalized_name for l in links if l.importance == "REQUIRED"]
        job.preferred = [l.skill.normalized_name for l in links if l.importance == "PREFERRED"]
        job.save(update_fields=["required", "preferred"])


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0003_applicationstatushistory_candidateskill_jobskill_and_more"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
