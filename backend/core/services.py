import logging
from kombu.exceptions import KombuError
from pydantic import ValidationError as PydanticValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from .llm import Resume as ResumeSchema
from .matching import calculate_and_save_match
from .models import (
    Application,
    ApplicationStatusHistory,
    CandidateProfile,
    Job,
    JobSkill,
    RecruiterProfile,
    Resume,
    Skill,
    User,
)
from .normalization import normalize_email, normalize_name, normalize_phone, normalize_skills
from .services_intake import detect_duplicates_for_candidate
from .tasks import (
    parse_application_resume_task,
    recalculate_application_match_task,
    recalculate_job_matches_task,
)

log = logging.getLogger(__name__)
ALLOWED_STATUSES = ("SHORTLISTED", "UNDER_REVIEW")


class DuplicateResourceError(Exception):
    """Raised when creating a record would violate uniqueness."""


def _blacklist_user_tokens(user: User) -> None:
    for token in OutstandingToken.objects.filter(user=user):
        BlacklistedToken.objects.get_or_create(token=token)


def register_candidate(*, email: str, password: str, full_name: str = "", phone: str = "") -> User:
    normalized = normalize_email(email)
    if User.objects.filter(email=normalized).exists():
        raise DuplicateResourceError("An account with this email already exists.")
    raw_phone = (phone or "").strip()
    try:
        norm_phone = normalize_phone(raw_phone) if raw_phone else ""
    except ValueError as exc:
        raise ValidationError({"phone": [str(exc)]})
    try:
        with transaction.atomic():
            # Public registration always creates CANDIDATE regardless of client input.
            user = User.objects.create_user(
                email=normalized,
                password=password,
                role=User.Role.CANDIDATE,
                is_active=True,
                is_staff=False,
            )
            profile = CandidateProfile.objects.create(
                user=user,
                full_name=normalize_name(full_name),
                phone=raw_phone,
                normalized_phone=norm_phone,
                source=CandidateProfile.Source.SELF_REGISTER,
            )
    except IntegrityError as exc:
        raise DuplicateResourceError("An account with this email already exists.") from exc
    detect_duplicates_for_candidate(profile)
    return user


def list_recruiters():
    return (
        User.objects.filter(role=User.Role.RECRUITER)
        .select_related("recruiter_profile")
        .order_by("created_at")
    )


def create_recruiter(*, email: str, password: str, full_name: str = "", department: str = "") -> User:
    normalized = normalize_email(email)
    if User.objects.filter(email=normalized).exists():
        raise DuplicateResourceError("A user with this email already exists.")
    try:
        with transaction.atomic():
            user = User.objects.create_user(
                email=normalized,
                password=password,
                role=User.Role.RECRUITER,
                is_active=True,
                is_staff=False,
            )
            RecruiterProfile.objects.create(
                user=user,
                full_name=(full_name or "").strip(),
                department=(department or "").strip(),
            )
            return user
    except IntegrityError as exc:
        raise DuplicateResourceError("A user with this email already exists.") from exc


def set_recruiter_active(recruiter_id, is_active: bool) -> User:
    recruiter = get_object_or_404(User, pk=recruiter_id, role=User.Role.RECRUITER)
    recruiter.is_active = bool(is_active)
    recruiter.save(update_fields=["is_active"])
    if not recruiter.is_active:
        _blacklist_user_tokens(recruiter)
    return recruiter


def sync_job_skills(job: Job, required: list[str], preferred: list[str] | None = None) -> None:
    req_names = normalize_skills(required or [])
    pref_names = [s for s in normalize_skills(preferred or []) if s not in req_names]
    if not req_names:
        raise ValidationError({"required": ["Add at least one required skill."]})

    JobSkill.objects.filter(job=job).delete()
    for name in req_names:
        skill, _ = Skill.objects.get_or_create(normalized_name=name, defaults={"name": name})
        JobSkill.objects.create(job=job, skill=skill, importance=JobSkill.Importance.REQUIRED, weight=1.0)
    for name in pref_names:
        skill, _ = Skill.objects.get_or_create(normalized_name=name, defaults={"name": name})
        JobSkill.objects.create(job=job, skill=skill, importance=JobSkill.Importance.PREFERRED, weight=1.0)


def is_job_open_for_applications(job: Job) -> bool:
    if job.status != Job.Status.PUBLISHED:
        return False
    if job.closing_date and job.closing_date < timezone.localdate():
        return False
    return True


def list_jobs_for_user(user: User):
    qs = Job.objects.select_related("recruiter").prefetch_related("job_skills__skill")
    if user.role == User.Role.ADMIN:
        return qs.all()
    if user.role == User.Role.RECRUITER:
        return qs.filter(recruiter=user)
    if user.role == User.Role.CANDIDATE:
        today = timezone.localdate()
        return qs.filter(status=Job.Status.PUBLISHED).filter(
            Q(closing_date__isnull=True) | Q(closing_date__gte=today)
        )
    return qs.none()


def create_job(user: User, validated_data: dict) -> Job:
    if user.role not in (User.Role.ADMIN, User.Role.RECRUITER):
        raise PermissionDenied("Only recruiters or admins can create jobs.")
    data = dict(validated_data)
    required = data.pop("required", [])
    preferred = data.pop("preferred", [])
    data.setdefault("status", Job.Status.PUBLISHED)
    with transaction.atomic():
        job = Job.objects.create(recruiter=user, **data)
        sync_job_skills(job, required, preferred)
    return job


def enqueue_job_rematch(job_id: str) -> bool:
    try:
        recalculate_job_matches_task.delay(str(job_id))
        return True
    except (KombuError, OSError) as exc:
        log.warning("Could not enqueue job rematch task: %s", type(exc).__name__)
        return False


def enqueue_application_rematch(application_id: str) -> bool:
    try:
        recalculate_application_match_task.delay(str(application_id))
        return True
    except (KombuError, OSError) as exc:
        log.warning("Could not enqueue application rematch task: %s", type(exc).__name__)
        return False


def update_job(user: User, job_id, validated_data: dict) -> Job:
    if user.role not in (User.Role.ADMIN, User.Role.RECRUITER):
        raise PermissionDenied("Only recruiters or admins can update jobs.")
    job = get_object_or_404(Job, pk=job_id)
    if user.role == User.Role.RECRUITER and job.recruiter_id != user.id:
        raise PermissionDenied("You can only update your own jobs.")
    data = dict(validated_data)
    required = data.pop("required", None)
    preferred = data.pop("preferred", None)
    skills_changed = required is not None or preferred is not None
    with transaction.atomic():
        for field, value in data.items():
            setattr(job, field, value)
        job.save()
        if skills_changed:
            existing_links = job.job_skills.select_related("skill")
            req_val = required if required is not None else [
                l.skill.normalized_name for l in existing_links if l.importance == JobSkill.Importance.REQUIRED
            ]
            pref_val = preferred if preferred is not None else [
                l.skill.normalized_name for l in existing_links if l.importance == JobSkill.Importance.PREFERRED
            ]
            sync_job_skills(job, req_val, pref_val)
            jid = str(job.id)
            transaction.on_commit(lambda: enqueue_job_rematch(jid))
    return job


def list_applications_for_user(user: User):
    qs = Application.objects.select_related(
        "job", "candidate", "candidate__user", "resume_file"
    ).prefetch_related(
        "status_history__changed_by",
        "match_results",
        "interviews__feedback__submitted_by",
    )
    if user.role == User.Role.ADMIN:
        return qs.all()
    if user.role == User.Role.RECRUITER:
        return qs.filter(job__recruiter=user)
    if user.role == User.Role.CANDIDATE:
        return qs.filter(candidate__user=user)
    return qs.none()


def get_application_for_user(user: User, application_id) -> Application:
    app = get_object_or_404(
        Application.objects.select_related(
            "job", "candidate", "candidate__user", "resume_file"
        ).prefetch_related(
            "status_history__changed_by",
            "match_results",
            "interviews__feedback__submitted_by",
        ),
        pk=application_id,
    )
    if user.role == User.Role.ADMIN:
        return app
    if user.role == User.Role.RECRUITER and app.job.recruiter_id == user.id:
        return app
    if user.role == User.Role.CANDIDATE and app.candidate.user_id == user.id:
        return app
    raise PermissionDenied("You do not have permission to access this application.")


def enqueue_resume_parse(application_id: str) -> bool:
    """Queue resume parsing on Celery. Falls back to FAILED if broker is unreachable."""
    try:
        parse_application_resume_task.delay(str(application_id))
        return True
    except (KombuError, OSError) as exc:
        log.warning("Could not enqueue resume parse task: %s", type(exc).__name__)
        app = Application.objects.filter(pk=application_id).first()
        if app and app.parse_status == "PENDING":
            app.parse_status = "FAILED"
            app.save(update_fields=["parse_status"])
            if app.resume_file_id:
                Resume.objects.filter(pk=app.resume_file_id).update(parse_status=Resume.ParseStatus.FAILED)
        return False


def submit_application(
    user: User,
    *,
    job: Job,
    resume: str = "",
    resume_id=None,
    name: str = "",
    phone: str = "",
) -> Application:
    if user.role != User.Role.CANDIDATE:
        raise PermissionDenied("Only candidates can submit applications.")
    if not is_job_open_for_applications(job):
        raise ValidationError({"detail": "This job is not open for applications."})

    profile, _ = CandidateProfile.objects.get_or_create(user=user)
    resume_obj = None
    if resume_id:
        resume_obj = get_object_or_404(Resume, pk=resume_id)
        if resume_obj.candidate_id != profile.id:
            raise PermissionDenied("You can only apply with your own uploaded resume.")

    resume_text = (resume or "").strip() or (resume_obj.extracted_text if resume_obj else "")
    if not resume_text.strip():
        raise ValidationError({"resume": ["Resume text is required (upload a readable PDF/DOCX or enter text)."]})

    # Identity and email always come from the authenticated user, never from the request body.
    email = normalize_email(user.email)
    applicant_name = (name or "").strip() or profile.full_name or email
    applicant_phone = (phone or "").strip() or profile.phone

    if Application.objects.filter(job=job, candidate=profile).exists() or Application.objects.filter(
        job=job, email=email
    ).exists():
        raise DuplicateResourceError("You have already applied for this job.")

    try:
        with transaction.atomic():
            app = Application.objects.create(
                job=job,
                candidate=profile,
                resume_file=resume_obj,
                name=applicant_name,
                email=email,
                phone=applicant_phone,
                resume=resume_text,
                parsed=None,
                parse_status="PENDING",
                status="SUBMITTED",
                source="WEB",
            )
            ApplicationStatusHistory.objects.create(
                application=app,
                changed_by=user,
                old_status="",
                new_status="SUBMITTED",
                note="Application submitted.",
            )
            if resume_obj:
                resume_obj.parse_status = Resume.ParseStatus.PENDING
                resume_obj.save(update_fields=["parse_status"])
            app_id = str(app.id)
            transaction.on_commit(lambda: enqueue_resume_parse(app_id))
            return app
    except IntegrityError as exc:
        raise DuplicateResourceError("You have already applied for this job.") from exc


def update_application_parsed(user: User, application_id, data: dict) -> Application:
    """Allow an authorized recruiter or admin to manually correct parsed resume data."""
    if user.role not in (User.Role.ADMIN, User.Role.RECRUITER):
        raise PermissionDenied("Only recruiters or admins can edit parsed resume data.")
    app = get_object_or_404(Application.objects.select_related("job"), pk=application_id)
    if user.role == User.Role.RECRUITER and app.job.recruiter_id != user.id:
        raise PermissionDenied("You can only edit applications for your own jobs.")

    clean_payload = {
        "skills": [str(s).strip() for s in (data.get("skills") or []) if str(s).strip()],
        "education": [str(e).strip() for e in (data.get("education") or []) if str(e).strip()],
        "experience": [str(e).strip() for e in (data.get("experience") or []) if str(e).strip()],
        "summary": str(data.get("summary") or "").strip(),
    }
    try:
        validated = ResumeSchema.model_validate(clean_payload).model_dump()
    except PydanticValidationError as exc:
        raise ValidationError({"detail": exc.errors()})

    with transaction.atomic():
        app.parsed = validated
        app.parse_status = "OK"
        app.save(update_fields=["parsed", "parse_status"])
        if app.resume_file_id:
            Resume.objects.filter(pk=app.resume_file_id).update(
                parsed_json=validated,
                parse_status=Resume.ParseStatus.OK,
            )
        app_id = str(app.id)
        transaction.on_commit(lambda: enqueue_application_rematch(app_id))
    return app


def rematch_application(user: User, application_id) -> Application:
    """Compute and store a fresh MatchResult snapshot immediately for an authorized reviewer."""
    if user.role not in (User.Role.ADMIN, User.Role.RECRUITER):
        raise PermissionDenied("Only recruiters or admins can recalculate match scores.")
    app = get_object_or_404(Application.objects.select_related("job", "candidate"), pk=application_id)
    if user.role == User.Role.RECRUITER and app.job.recruiter_id != user.id:
        raise PermissionDenied("You can only recalculate matches for your own jobs.")
    calculate_and_save_match(app)
    return get_application_for_user(user, application_id)


def reparse_application(user: User, application_id) -> Application:
    if user.role not in (User.Role.ADMIN, User.Role.RECRUITER):
        raise PermissionDenied("Only recruiters or admins can trigger resume parsing.")
    app = get_object_or_404(Application.objects.select_related("job"), pk=application_id)
    if user.role == User.Role.RECRUITER and app.job.recruiter_id != user.id:
        raise PermissionDenied("You can only re-parse applications for your own jobs.")

    app.parse_status = "PENDING"
    app.save(update_fields=["parse_status"])
    if app.resume_file_id:
        Resume.objects.filter(pk=app.resume_file_id).update(parse_status=Resume.ParseStatus.PENDING)
    enqueue_resume_parse(str(app.id))
    app.refresh_from_db()
    return app


def update_application_status(user: User, application_id, new_status: str, *, note: str = "") -> Application:
    from .services_pipeline import transition_application_status

    transition_application_status(user, application_id, new_status, note=note)
    return get_application_for_user(user, application_id)
