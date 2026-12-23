"""Human-in-the-loop AI drafts, approval center, and guarded email queue service."""
import logging
from kombu.exceptions import KombuError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .llm import generate_draft_content
from .models import AIOutput, Application, EmailQueue, Interview, Job, JobSkill, User

log = logging.getLogger(__name__)


def _check_draft_access(user: User, *, application: Application | None = None, job: Job | None = None) -> None:
    if user.role == User.Role.ADMIN:
        return
    if user.role == User.Role.RECRUITER:
        if application and application.job.recruiter_id == user.id:
            return
        if job and job.recruiter_id == user.id:
            return
    raise PermissionDenied("You do not have permission to manage drafts for this record.")


def create_ai_draft(
    user: User,
    *,
    output_type: str,
    application_id=None,
    job_id=None,
) -> AIOutput:
    """Create an AIOutput strictly as DRAFT. Never approves, queues, or sends anything."""
    if output_type not in AIOutput.OutputType.values:
        raise ValidationError({"output_type": ["Invalid draft output type."]})

    app = None
    job = None
    context: dict = {}

    if output_type == AIOutput.OutputType.JOB_DESCRIPTION:
        if not job_id:
            raise ValidationError({"jobId": ["jobId is required for JOB_DESCRIPTION drafts."]})
        job = get_object_or_404(Job.objects.prefetch_related("job_skills__skill"), pk=job_id)
        _check_draft_access(user, job=job)
        links = job.job_skills.all()
        context = {
            "job_title": job.title,
            "location": job.location,
            "experience": job.experience,
            "required_skills": [l.skill.normalized_name for l in links if l.importance == JobSkill.Importance.REQUIRED],
            "preferred_skills": [l.skill.normalized_name for l in links if l.importance == JobSkill.Importance.PREFERRED],
        }
    else:
        if not application_id:
            raise ValidationError({"applicationId": [f"applicationId is required for {output_type} drafts."]})
        app = get_object_or_404(
            Application.objects.select_related("job", "candidate"),
            pk=application_id,
        )
        job = app.job
        _check_draft_access(user, application=app)
        context = {
            "candidate_name": app.name,
            "job_title": job.title,
            "application_status": app.status,
        }
        if output_type == AIOutput.OutputType.INTERVIEW_INVITE:
            latest_iv = Interview.objects.filter(application=app).order_by("-scheduled_at").first()
            if latest_iv:
                context["round_name"] = latest_iv.round_name
                context["interview_time"] = latest_iv.scheduled_at.isoformat()
                context["interview_link"] = latest_iv.location_or_link
        elif output_type == AIOutput.OutputType.FEEDBACK_SUMMARY:
            feedbacks = []
            strengths = []
            concerns = []
            for iv in Interview.objects.filter(application=app).prefetch_related("feedback"):
                for fb in iv.feedback.all():
                    feedbacks.append(f"{iv.round_name}: {fb.rating}/5 ({fb.recommendation}) {fb.notes}")
                    if fb.strengths:
                        strengths.append(fb.strengths)
                    if fb.concerns:
                        concerns.append(fb.concerns)
            context["feedback_notes"] = feedbacks
            context["strengths"] = strengths
            context["concerns"] = concerns

    content = generate_draft_content(output_type, context)
    if output_type in AIOutput.EMAIL_TYPES:
        content["to_email"] = app.email

    return AIOutput.objects.create(
        output_type=output_type,
        application=app,
        job=job,
        content_json=content,
        status=AIOutput.Status.DRAFT,
        created_by=user,
    )


def list_ai_outputs_for_user(user: User, status_filter: str | None = None):
    qs = AIOutput.objects.select_related(
        "application", "job", "created_by", "approved_by"
    )
    if user.role == User.Role.ADMIN:
        pass
    elif user.role == User.Role.RECRUITER:
        qs = qs.filter(job__recruiter=user)
    else:
        raise PermissionDenied("Only recruiters or admins can access AI drafts.")
    if status_filter and status_filter.upper() in AIOutput.Status.values:
        qs = qs.filter(status=status_filter.upper())
    return qs


def list_email_queue_for_user(user: User):
    qs = EmailQueue.objects.select_related("ai_output", "ai_output__job")
    if user.role == User.Role.ADMIN:
        return qs
    if user.role == User.Role.RECRUITER:
        return qs.filter(ai_output__job__recruiter=user)
    raise PermissionDenied("Only recruiters or admins can view the email queue.")


def edit_ai_output(user: User, output_id, content_json: dict) -> AIOutput:
    item = get_object_or_404(AIOutput.objects.select_related("application__job", "job"), pk=output_id)
    _check_draft_access(user, application=item.application, job=item.job)
    if item.status != AIOutput.Status.DRAFT:
        raise ValidationError({"detail": f"Only DRAFT items can be edited (current status: {item.status})."})
    updated = dict(item.content_json or {})
    updated.update(content_json or {})
    if item.output_type in AIOutput.EMAIL_TYPES and item.application:
        # Recipient always stays bound to the application email.
        updated["to_email"] = item.application.email
    item.content_json = updated
    item.save(update_fields=["content_json", "updated_at"])
    return item


def enqueue_email_send(email_queue_id: str) -> bool:
    from .tasks import send_email_queue_item_task

    try:
        send_email_queue_item_task.delay(str(email_queue_id))
        return True
    except (KombuError, OSError) as exc:
        log.warning("Could not enqueue email send task: %s", type(exc).__name__)
        return False


def approve_ai_output(user: User, output_id) -> AIOutput:
    item = get_object_or_404(AIOutput.objects.select_related("application__job", "job"), pk=output_id)
    _check_draft_access(user, application=item.application, job=item.job)
    if item.status != AIOutput.Status.DRAFT:
        raise ValidationError({"detail": f"Only DRAFT items can be approved (current status: {item.status})."})

    queued_email_id = None
    with transaction.atomic():
        item.status = AIOutput.Status.APPROVED
        item.approved_by = user
        item.approved_at = timezone.now()
        item.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])

        if item.output_type in AIOutput.EMAIL_TYPES:
            if not item.application:
                raise ValidationError({"detail": "Email draft must be linked to an application."})
            content = item.content_json or {}
            subject = str(content.get("subject") or "").strip()
            body = str(content.get("body") or "").strip()
            if not subject or not body:
                raise ValidationError({"detail": "Email subject and body are required before approval."})
            email_item = EmailQueue.objects.create(
                ai_output=item,
                recipient_email=item.application.email,
                subject=subject[:255],
                body=body,
                status=EmailQueue.Status.QUEUED,
            )
            queued_email_id = str(email_item.id)
            transaction.on_commit(lambda: enqueue_email_send(queued_email_id))
    return item


def reject_ai_output(user: User, output_id) -> AIOutput:
    item = get_object_or_404(AIOutput.objects.select_related("application__job", "job"), pk=output_id)
    _check_draft_access(user, application=item.application, job=item.job)
    if item.status != AIOutput.Status.DRAFT:
        raise ValidationError({"detail": f"Only DRAFT items can be rejected (current status: {item.status})."})
    item.status = AIOutput.Status.REJECTED
    item.approved_by = user
    item.approved_at = timezone.now()
    item.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
    return item
