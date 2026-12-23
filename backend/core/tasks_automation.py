"""Celery tasks for outgoing HMAC webhooks (with exponential backoff) and Beat schedules."""
from datetime import timedelta
import json
import logging
import time
from celery import shared_task
import requests
from django.conf import settings
from django.utils import timezone

from .models import AutomationLog, WebhookDelivery
from .services_automation import (
    compute_webhook_signature,
    log_automation_run,
    run_close_expired_jobs,
    run_interview_reminders,
    run_stuck_application_alerts,
    run_weekly_report,
)

log = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=5)
def deliver_webhook_task(self, delivery_id: str) -> str:
    """Deliver an outgoing HMAC-signed webhook with exponential backoff retries."""
    started = time.monotonic()
    delivery = WebhookDelivery.objects.select_related("webhook_event").filter(pk=delivery_id).first()
    if not delivery:
        return "MISSING"
    if delivery.status == WebhookDelivery.Status.DELIVERED:
        return "ALREADY_DELIVERED"

    raw_body = json.dumps(delivery.payload_json, separators=(",", ":"), sort_keys=True).encode("utf-8")
    secret = getattr(settings, "CRM_WEBHOOK_SECRET", "") or ""
    signature = compute_webhook_signature(raw_body, secret) if secret else delivery.signature
    idem_key = delivery.webhook_event.idempotency_key if delivery.webhook_event else str(delivery.id)

    headers = {
        "Content-Type": "application/json",
        "X-Signature": signature,
        "X-Idempotency-Key": idem_key,
        "X-HireFlow-Event": delivery.event_type,
    }

    delivery.attempts += 1
    delivery.signature = signature
    last_error = ""
    http_status = None

    try:
        response = requests.post(delivery.target_url, data=raw_body, headers=headers, timeout=15)
        http_status = response.status_code
        delivery.last_http_status = http_status
        if 200 <= http_status < 300:
            delivery.status = WebhookDelivery.Status.DELIVERED
            delivery.error_message = ""
            delivery.next_retry_at = None
            delivery.delivered_at = timezone.now()
            delivery.save(
                update_fields=[
                    "attempts",
                    "signature",
                    "last_http_status",
                    "status",
                    "error_message",
                    "next_retry_at",
                    "delivered_at",
                    "updated_at",
                ]
            )
            log_automation_run(
                task_name="deliver_webhook_task",
                status=AutomationLog.Status.SUCCESS,
                started_at=started,
                summary=f"Delivered {delivery.event_type} (HTTP {http_status}, attempt {delivery.attempts})",
                details_json={"delivery_id": str(delivery.id), "http_status": http_status, "attempt": delivery.attempts},
                related_object_type="webhook_delivery",
                related_object_id=str(delivery.id),
            )
            return "DELIVERED"
        last_error = f"HTTP {http_status}"
    except requests.RequestException as exc:
        last_error = type(exc).__name__

    base_delay = max(1, int(getattr(settings, "WEBHOOK_RETRY_BASE_SECONDS", 2)))
    if delivery.attempts < delivery.max_attempts:
        delay_seconds = base_delay * (2 ** (delivery.attempts - 1))
        delivery.status = WebhookDelivery.Status.RETRYING
        delivery.error_message = last_error
        delivery.next_retry_at = timezone.now() + timedelta(seconds=delay_seconds)
        delivery.save(
            update_fields=[
                "attempts",
                "signature",
                "last_http_status",
                "status",
                "error_message",
                "next_retry_at",
                "updated_at",
            ]
        )
        log_automation_run(
            task_name="deliver_webhook_task",
            status=AutomationLog.Status.FAILED,
            started_at=started,
            summary=f"Attempt {delivery.attempts}/{delivery.max_attempts} failed ({last_error}); retrying in {delay_seconds}s",
            details_json={"delivery_id": str(delivery.id), "attempt": delivery.attempts, "retry_in": delay_seconds},
            related_object_type="webhook_delivery",
            related_object_id=str(delivery.id),
            error_message=last_error,
        )
        raise self.retry(countdown=delay_seconds, exc=RuntimeError(last_error))

    delivery.status = WebhookDelivery.Status.FAILED
    delivery.error_message = last_error
    delivery.next_retry_at = None
    delivery.save(
        update_fields=[
            "attempts",
            "signature",
            "last_http_status",
            "status",
            "error_message",
            "next_retry_at",
            "updated_at",
        ]
    )
    log_automation_run(
        task_name="deliver_webhook_task",
        status=AutomationLog.Status.FAILED,
        started_at=started,
        summary=f"Webhook FAILED permanently after {delivery.attempts} attempts ({last_error})",
        details_json={"delivery_id": str(delivery.id), "attempts": delivery.attempts},
        related_object_type="webhook_delivery",
        related_object_id=str(delivery.id),
        error_message=last_error,
    )
    return "FAILED"


@shared_task(bind=True, max_retries=0)
def send_interview_reminders_task(self) -> dict:
    return run_interview_reminders()


@shared_task(bind=True, max_retries=0)
def flag_stuck_applications_task(self) -> dict:
    return run_stuck_application_alerts()


@shared_task(bind=True, max_retries=0)
def close_expired_jobs_task(self) -> dict:
    return run_close_expired_jobs()


@shared_task(bind=True, max_retries=0)
def generate_weekly_report_task(self) -> dict:
    return run_weekly_report()
