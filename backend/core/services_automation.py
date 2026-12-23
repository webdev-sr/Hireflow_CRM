"""Automation logging, outgoing HMAC webhook queuing, and scheduled job helpers."""
from datetime import timedelta
import hashlib
import hmac
import json
import logging
import time
from kombu.exceptions import KombuError
from django.conf import settings
from django.db.models import Count, Max
from django.utils import timezone

from .models import (
    Application,
    ApplicationStatusHistory,
    AutomationLog,
    Interview,
    Job,
    WebhookDelivery,
    WebhookEvent,
)

log = logging.getLogger(__name__)
TERMINAL_STATUSES = {
    Application.Status.HIRED,
    Application.Status.REJECTED,
    Application.Status.WITHDRAWN,
}


def compute_webhook_signature(raw_body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def log_automation_run(
    *,
    task_name: str,
    status: str,
    started_at: float,
    summary: str = "",
    details_json: dict | None = None,
    related_object_type: str = "",
    related_object_id: str = "",
    error_message: str = "",
) -> AutomationLog:
    duration_ms = max(0, int((time.monotonic() - started_at) * 1000))
    return AutomationLog.objects.create(
        task_name=task_name,
        status=status,
        duration_ms=duration_ms,
        summary=summary[:255],
        details_json=details_json or {},
        related_object_type=related_object_type[:60],
        related_object_id=str(related_object_id)[:120],
        error_message=error_message,
    )


def queue_status_change_automation(
    application: Application,
    history: ApplicationStatusHistory,
) -> WebhookDelivery | None:
    """Queue an internal notification log and HMAC-signed outgoing webhook for a status change."""
    started = time.monotonic()
    payload = {
        "event": "application.status_changed",
        "application_id": str(application.id),
        "job_id": str(application.job_id),
        "job_title": application.job.title,
        "candidate_email": application.email,
        "old_status": history.old_status,
        "new_status": history.new_status,
        "history_id": str(history.id),
        "occurred_at": history.created_at.isoformat(),
    }

    log_automation_run(
        task_name="status_change_notification",
        status=AutomationLog.Status.SUCCESS,
        started_at=started,
        summary=f"{application.email}: {history.old_status} -> {history.new_status}",
        details_json=payload,
        related_object_type="application",
        related_object_id=str(application.id),
    )

    target_url = getattr(settings, "CRM_WEBHOOK_URL", "") or ""
    if not target_url:
        return None

    idem_key = f"status-{application.id}-{history.id}"
    event, _ = WebhookEvent.objects.get_or_create(
        idempotency_key=idem_key,
        defaults={
            "source": "HIREFLOW_OUTGOING",
            "payload_json": payload,
            "signature_valid": True,
            "status": WebhookEvent.Status.PROCESSED,
            "processed_at": timezone.now(),
        },
    )

    raw_body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    secret = getattr(settings, "CRM_WEBHOOK_SECRET", "") or ""
    signature = compute_webhook_signature(raw_body, secret) if secret else ""

    delivery = WebhookDelivery.objects.create(
        webhook_event=event,
        target_url=target_url,
        event_type="application.status_changed",
        payload_json=payload,
        signature=signature,
        status=WebhookDelivery.Status.PENDING,
        max_attempts=getattr(settings, "WEBHOOK_MAX_ATTEMPTS", 3),
    )

    from .tasks_automation import deliver_webhook_task

    try:
        deliver_webhook_task.delay(str(delivery.id))
    except (KombuError, OSError) as exc:
        log.warning("Could not enqueue outgoing webhook delivery: %s", type(exc).__name__)
    return delivery


def run_interview_reminders(*, now=None) -> dict:
    """Create idempotent reminder logs for scheduled interviews within the next 24 hours.

    Never rejects or advances any applicant.
    """
    started = time.monotonic()
    now = now or timezone.now()
    horizon = now + timedelta(hours=24)

    upcoming = Interview.objects.select_related("application", "application__job").filter(
        status=Interview.Status.SCHEDULED,
        scheduled_at__gte=now,
        scheduled_at__lte=horizon,
    )

    created = 0
    skipped = 0
    for iv in upcoming:
        already = AutomationLog.objects.filter(
            task_name="send_interview_reminders_task",
            related_object_type="interview_reminder",
            related_object_id=str(iv.id),
            status=AutomationLog.Status.SUCCESS,
        ).exists()
        if already:
            skipped += 1
            continue
        log_automation_run(
            task_name="send_interview_reminders_task",
            status=AutomationLog.Status.SUCCESS,
            started_at=started,
            summary=f"Reminder queued for {iv.round_name} ({iv.application.email})",
            details_json={
                "interview_id": str(iv.id),
                "application_id": str(iv.application_id),
                "scheduled_at": iv.scheduled_at.isoformat(),
                "round_name": iv.round_name,
            },
            related_object_type="interview_reminder",
            related_object_id=str(iv.id),
        )
        created += 1

    if created == 0:
        log_automation_run(
            task_name="send_interview_reminders_task",
            status=AutomationLog.Status.SKIPPED if skipped else AutomationLog.Status.SUCCESS,
            started_at=started,
            summary=f"Interview reminders checked: {created} new, {skipped} already logged",
            details_json={"created": created, "skipped": skipped},
        )
    return {"created": created, "skipped": skipped}


def run_stuck_application_alerts(*, now=None, days: int = 5) -> dict:
    """Flag non-terminal applications unchanged for >= 5 days.

    Creates recruiter alerts only; never rejects or advances anyone.
    """
    started = time.monotonic()
    now = now or timezone.now()
    cutoff = now - timedelta(days=days)
    today_key = now.date().isoformat()

    candidates = (
        Application.objects.exclude(status__in=TERMINAL_STATUSES)
        .annotate(last_change=Max("status_history__created_at"))
        .select_related("job")
    )

    alerted = 0
    skipped = 0
    for app in candidates:
        last_activity = app.last_change or app.created_at
        if last_activity > cutoff:
            continue
        alert_key = f"{app.id}:{today_key}"
        already = AutomationLog.objects.filter(
            task_name="flag_stuck_applications_task",
            related_object_type="stuck_alert",
            related_object_id=alert_key,
        ).exists()
        if already:
            skipped += 1
            continue
        log_automation_run(
            task_name="flag_stuck_applications_task",
            status=AutomationLog.Status.SUCCESS,
            started_at=started,
            summary=f"Stuck >= {days}d: {app.email} in {app.status} ({app.job.title})",
            details_json={
                "application_id": str(app.id),
                "job_id": str(app.job_id),
                "status": app.status,
                "last_activity": last_activity.isoformat(),
                "days_threshold": days,
            },
            related_object_type="stuck_alert",
            related_object_id=alert_key,
        )
        alerted += 1

    if alerted == 0:
        log_automation_run(
            task_name="flag_stuck_applications_task",
            status=AutomationLog.Status.SKIPPED if skipped else AutomationLog.Status.SUCCESS,
            started_at=started,
            summary=f"Stuck check complete: {alerted} new alerts, {skipped} already flagged today",
            details_json={"alerted": alerted, "skipped": skipped},
        )
    return {"alerted": alerted, "skipped": skipped}


def run_close_expired_jobs(*, today=None) -> dict:
    """Close PUBLISHED jobs whose closing_date has passed. Never alters applications."""
    started = time.monotonic()
    today = today or timezone.localdate()
    expired_qs = Job.objects.filter(status=Job.Status.PUBLISHED, closing_date__lt=today)
    expired_ids = [str(j.id) for j in expired_qs]
    closed_count = expired_qs.update(status=Job.Status.CLOSED)

    log_automation_run(
        task_name="close_expired_jobs_task",
        status=AutomationLog.Status.SUCCESS,
        started_at=started,
        summary=f"Closed {closed_count} expired job(s)",
        details_json={"closed_count": closed_count, "job_ids": expired_ids},
        related_object_type="job_auto_close",
        related_object_id=today.isoformat(),
    )
    return {"closed_count": closed_count, "job_ids": expired_ids}


def run_weekly_report(*, now=None) -> dict:
    """Generate an idempotent weekly aggregate summary log (one per ISO week)."""
    started = time.monotonic()
    now = now or timezone.now()
    iso_year, iso_week, _ = now.isocalendar()
    week_key = f"{iso_year}-W{iso_week:02d}"

    existing = AutomationLog.objects.filter(
        task_name="generate_weekly_report_task",
        related_object_type="weekly_report",
        related_object_id=week_key,
        status=AutomationLog.Status.SUCCESS,
    ).first()
    if existing:
        return {"status": "skipped", "week_key": week_key, "report": existing.details_json}

    week_ago = now - timedelta(days=7)
    status_counts = {
        row["status"]: row["total"]
        for row in Application.objects.values("status").annotate(total=Count("id"))
    }
    report = {
        "week_key": week_key,
        "total_jobs": Job.objects.count(),
        "total_applications": Application.objects.count(),
        "new_applications_7d": Application.objects.filter(created_at__gte=week_ago).count(),
        "interviews_scheduled_7d": Interview.objects.filter(created_at__gte=week_ago).count(),
        "by_status": status_counts,
    }
    log_automation_run(
        task_name="generate_weekly_report_task",
        status=AutomationLog.Status.SUCCESS,
        started_at=started,
        summary=f"Weekly report {week_key}: {report['total_applications']} total applications",
        details_json=report,
        related_object_type="weekly_report",
        related_object_id=week_key,
    )
    return {"status": "created", "week_key": week_key, "report": report}
