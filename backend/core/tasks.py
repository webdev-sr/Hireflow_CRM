"""Celery background tasks for advisory AI processing, matching, and approved emails."""
import logging
from celery import shared_task
from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone
from .llm import parse_resume
from .matching import calculate_and_save_match
from .models import AIOutput, Application, EmailQueue, Resume

log = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=0)
def parse_application_resume_task(self, application_id: str) -> str:
    """Parse an application's resume in the background, then save a fresh match snapshot.

    Advisory only: updates parsed JSON, parse_status, and match_results; never changes status.
    """
    app = (
        Application.objects.filter(pk=application_id)
        .select_related("job", "candidate", "resume_file")
        .first()
    )
    if not app:
        log.warning("parse_application_resume_task skipped: application not found")
        return "MISSING"

    parsed = parse_resume(app.resume)
    if parsed is not None:
        app.parsed = parsed
        app.parse_status = "OK"
        app.save(update_fields=["parsed", "parse_status"])
        if app.resume_file_id:
            Resume.objects.filter(pk=app.resume_file_id).update(
                parsed_json=parsed,
                parse_status=Resume.ParseStatus.OK,
            )
        calculate_and_save_match(app)
        return "OK"

    app.parse_status = "FAILED"
    app.save(update_fields=["parse_status"])
    if app.resume_file_id:
        Resume.objects.filter(pk=app.resume_file_id).update(
            parse_status=Resume.ParseStatus.FAILED,
        )
    calculate_and_save_match(app)
    return "FAILED"


@shared_task(bind=True, max_retries=0)
def recalculate_application_match_task(self, application_id: str) -> float | None:
    app = Application.objects.filter(pk=application_id).select_related("job", "candidate").first()
    if not app:
        return None
    snapshot = calculate_and_save_match(app)
    return snapshot.score


@shared_task(bind=True, max_retries=0)
def recalculate_job_matches_task(self, job_id: str) -> int:
    apps = Application.objects.filter(job_id=job_id).select_related("job", "candidate")
    count = 0
    for app in apps:
        calculate_and_save_match(app)
        count += 1
    return count


@shared_task(bind=True, max_retries=0)
def recalculate_candidate_matches_task(self, candidate_id: str) -> int:
    apps = Application.objects.filter(candidate_id=candidate_id).select_related("job", "candidate")
    count = 0
    for app in apps:
        calculate_and_save_match(app)
        count += 1
    return count


@shared_task(bind=True, max_retries=0)
def send_email_queue_item_task(self, email_queue_id: str) -> str:
    """Send an email ONLY if its linked AIOutput is APPROVED with approver + timestamp.

    Refuses to send anything unapproved (DRAFT, REJECTED, or missing approval metadata).
    """
    item = EmailQueue.objects.select_related("ai_output").filter(pk=email_queue_id).first()
    if not item:
        return "MISSING"
    if item.status == EmailQueue.Status.SENT:
        return "ALREADY_SENT"

    output = item.ai_output
    if (
        not output
        or output.status != AIOutput.Status.APPROVED
        or not output.approved_by_id
        or not output.approved_at
        or output.output_type not in AIOutput.EMAIL_TYPES
    ):
        item.status = EmailQueue.Status.FAILED
        item.error_message = "Refused: linked AI output is not APPROVED with approver metadata."
        item.save(update_fields=["status", "error_message"])
        log.warning("Refused to send unapproved email_queue item %s", email_queue_id)
        return "REFUSED_UNAPPROVED"

    item.attempts += 1
    try:
        send_mail(
            subject=item.subject,
            message=item.body,
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@hireflow.local"),
            recipient_list=[item.recipient_email],
            fail_silently=False,
        )
        item.status = EmailQueue.Status.SENT
        item.error_message = ""
        item.sent_at = timezone.now()
        item.save(update_fields=["status", "attempts", "error_message", "sent_at"])
        return "SENT"
    except Exception as exc:
        item.status = EmailQueue.Status.FAILED
        item.error_message = type(exc).__name__
        item.save(update_fields=["status", "attempts", "error_message"])
        log.warning("Email send failed for %s: %s", email_queue_id, type(exc).__name__)
        return "FAILED"


# Re-export automation & Beat tasks so Celery autodiscovery registers them.
from .tasks_automation import (  # noqa: E402,F401
    close_expired_jobs_task,
    deliver_webhook_task,
    flag_stuck_applications_task,
    generate_weekly_report_task,
    send_interview_reminders_task,
)
