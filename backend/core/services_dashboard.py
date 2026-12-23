"""Dashboard aggregates, time-to-hire from status history, automation monitor, and safe CSV export."""
import csv
import io
from django.db.models import Count, Min, Q
from rest_framework.exceptions import PermissionDenied

from .models import (
    Application,
    ApplicationStatusHistory,
    AutomationLog,
    CandidateProfile,
    EmailQueue,
    Job,
    User,
    WebhookDelivery,
)

FUNNEL_STAGES = [
    Application.Status.SUBMITTED,
    Application.Status.UNDER_REVIEW,
    Application.Status.SHORTLISTED,
    Application.Status.INTERVIEW_SCHEDULED,
    Application.Status.INTERVIEW_COMPLETED,
    Application.Status.OFFERED,
    Application.Status.HIRED,
    Application.Status.REJECTED,
    Application.Status.WITHDRAWN,
]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value) -> str:
    """Prevent spreadsheet formula injection (CSV/Excel CWE-1236)."""
    if value is None:
        return ""
    text = str(value)
    if text and (text[0] in _FORMULA_PREFIXES or text.lstrip()[:1] in _FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _scoped_querysets(user: User):
    if user.role == User.Role.ADMIN:
        return Job.objects.all(), Application.objects.all()
    if user.role == User.Role.RECRUITER:
        return Job.objects.filter(recruiter=user), Application.objects.filter(job__recruiter=user)
    raise PermissionDenied("Only recruiters or admins can view dashboards.")


def compute_time_to_hire(applications_qs) -> dict:
    """Compute time-to-hire in days from immutable ApplicationStatusHistory rows."""
    app_ids = list(applications_qs.values_list("id", flat=True))
    if not app_ids:
        return {"hired_count": 0, "avg_days": None, "min_days": None, "max_days": None}

    rows = (
        ApplicationStatusHistory.objects.filter(
            application_id__in=app_ids,
            new_status__in=[Application.Status.SUBMITTED, Application.Status.HIRED],
        )
        .values("application_id")
        .annotate(
            submitted_at=Min("created_at", filter=Q(new_status=Application.Status.SUBMITTED)),
            hired_at=Min("created_at", filter=Q(new_status=Application.Status.HIRED)),
        )
    )

    durations = []
    for row in rows:
        submitted_at = row["submitted_at"]
        hired_at = row["hired_at"]
        if submitted_at and hired_at and hired_at >= submitted_at:
            days = (hired_at - submitted_at).total_seconds() / 86400.0
            durations.append(days)

    if not durations:
        return {"hired_count": 0, "avg_days": None, "min_days": None, "max_days": None}

    return {
        "hired_count": len(durations),
        "avg_days": round(sum(durations) / len(durations), 2),
        "min_days": round(min(durations), 2),
        "max_days": round(max(durations), 2),
    }


def _build_automation_monitor(user: User) -> dict:
    if user.role == User.Role.RECRUITER:
        email_qs = EmailQueue.objects.filter(ai_output__job__recruiter=user)
        email_counts = {
            row["status"]: row["total"]
            for row in email_qs.values("status").annotate(total=Count("id"))
        }
        return {
            "scope": "own_emails_only",
            "tasks": [],
            "task_totals": None,
            "email_queue": {
                "QUEUED": email_counts.get(EmailQueue.Status.QUEUED, 0),
                "SENT": email_counts.get(EmailQueue.Status.SENT, 0),
                "FAILED": email_counts.get(EmailQueue.Status.FAILED, 0),
            },
            "webhooks": None,
            "recent_logs": [],
        }

    task_rows = list(
        AutomationLog.objects.values("task_name", "status")
        .annotate(total=Count("id"))
        .order_by("task_name", "status")
    )
    status_totals = {"SUCCESS": 0, "FAILED": 0, "SKIPPED": 0}
    for row in task_rows:
        status_totals[row["status"]] = status_totals.get(row["status"], 0) + row["total"]

    email_counts = {
        row["status"]: row["total"]
        for row in EmailQueue.objects.values("status").annotate(total=Count("id"))
    }
    webhook_counts = {
        row["status"]: row["total"]
        for row in WebhookDelivery.objects.values("status").annotate(total=Count("id"))
    }
    retried_count = WebhookDelivery.objects.filter(attempts__gt=1).count()

    recent_logs = [
        {
            "id": str(log.id),
            "task_name": log.task_name,
            "status": log.status,
            "duration_ms": log.duration_ms,
            "summary": log.summary,
            "error_message": log.error_message,
            "created_at": log.created_at.isoformat(),
        }
        for log in AutomationLog.objects.all()[:20]
    ]

    return {
        "scope": "all",
        "tasks": task_rows,
        "task_totals": status_totals,
        "email_queue": {
            "QUEUED": email_counts.get(EmailQueue.Status.QUEUED, 0),
            "SENT": email_counts.get(EmailQueue.Status.SENT, 0),
            "FAILED": email_counts.get(EmailQueue.Status.FAILED, 0),
        },
        "webhooks": {
            "PENDING": webhook_counts.get(WebhookDelivery.Status.PENDING, 0),
            "RETRYING": webhook_counts.get(WebhookDelivery.Status.RETRYING, 0),
            "DELIVERED": webhook_counts.get(WebhookDelivery.Status.DELIVERED, 0),
            "FAILED": webhook_counts.get(WebhookDelivery.Status.FAILED, 0),
            "retried_count": retried_count,
        },
        "recent_logs": recent_logs,
    }


def get_dashboard_summary(user: User) -> dict:
    jobs_qs, apps_qs = _scoped_querysets(user)

    raw_funnel = {
        row["status"]: row["total"]
        for row in apps_qs.values("status").annotate(total=Count("id"))
    }
    funnel = [{"status": st, "count": raw_funnel.get(st, 0)} for st in FUNNEL_STAGES]

    # LEFT JOIN equivalent keeps jobs with zero applications.
    apps_per_job = [
        {
            "job_id": str(j.id),
            "title": j.title,
            "status": j.status,
            "applications": j.application_count,
        }
        for j in jobs_qs.annotate(application_count=Count("applications")).order_by(
            "-application_count", "title"
        )
    ]

    application_sources = [
        {"source": row["source"] or "UNKNOWN", "count": row["total"]}
        for row in apps_qs.values("source").annotate(total=Count("id")).order_by("-total", "source")
    ]

    candidate_sources = []
    if user.role == User.Role.ADMIN:
        candidate_sources = [
            {"source": row["source"] or "UNKNOWN", "count": row["total"]}
            for row in CandidateProfile.objects.values("source")
            .annotate(total=Count("id"))
            .order_by("-total", "source")
        ]

    return {
        "scope": "all" if user.role == User.Role.ADMIN else "own",
        "totals": {
            "jobs": jobs_qs.count(),
            "applications": apps_qs.count(),
        },
        "funnel": funnel,
        "time_to_hire": compute_time_to_hire(apps_qs),
        "applications_per_job": apps_per_job,
        "source_analytics": {
            "applications": application_sources,
            "candidates": candidate_sources,
        },
        "automation_monitor": _build_automation_monitor(user),
    }


def export_applications_csv(user: User) -> str:
    _, apps_qs = _scoped_querysets(user)
    apps = (
        apps_qs.select_related("job", "candidate")
        .prefetch_related("match_results")
        .order_by("-created_at")
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "Application ID",
        "Job Title",
        "Candidate Name",
        "Email",
        "Status",
        "Source",
        "Match Score",
        "Parse Status",
        "Applied At",
    ])
    for app in apps:
        latest_match = next(iter(app.match_results.all()), None)
        score = latest_match.score if latest_match else ""
        writer.writerow([
            sanitize_csv_cell(app.id),
            sanitize_csv_cell(app.job.title),
            sanitize_csv_cell(app.name),
            sanitize_csv_cell(app.email),
            sanitize_csv_cell(app.status),
            sanitize_csv_cell(app.source),
            sanitize_csv_cell(score),
            sanitize_csv_cell(app.parse_status),
            sanitize_csv_cell(app.created_at.isoformat()),
        ])
    return buffer.getvalue()
