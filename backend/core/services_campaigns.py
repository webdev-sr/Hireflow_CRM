"""Candidate segments and job-alert campaigns with strict opt-in & approval rules."""
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Campaign, CampaignEvent, CandidateProfile, Job, Segment, User
from .normalization import normalize_skills


def _check_segment_access(user: User, segment: Segment) -> None:
    if user.role == User.Role.ADMIN:
        return
    if user.role == User.Role.RECRUITER and segment.created_by_id == user.id:
        return
    raise PermissionDenied("You do not have permission to access this segment.")


def _check_campaign_access(user: User, campaign: Campaign) -> None:
    if user.role == User.Role.ADMIN:
        return
    if user.role == User.Role.RECRUITER and campaign.created_by_id == user.id:
        return
    raise PermissionDenied("You do not have permission to access this campaign.")


def _matching_candidates_qs(segment: Segment):
    """Return ALL candidates matching segment skill/location criteria (including opted-out for counting)."""
    qs = CandidateProfile.objects.select_related("user").prefetch_related("candidate_skills__skill")
    if segment.location:
        qs = qs.filter(location__icontains=segment.location.strip())
    skills = normalize_skills(segment.skills_json or [])
    if skills:
        qs = qs.filter(candidate_skills__skill__normalized_name__in=skills).distinct()
    return qs


def get_segment_audience(segment: Segment) -> tuple[list[CandidateProfile], int]:
    """Return (opted_in_candidates, opted_out_excluded_count)."""
    all_matching = list(_matching_candidates_qs(segment))
    opted_in = [c for c in all_matching if c.marketing_opt_in]
    excluded_opt_out = len(all_matching) - len(opted_in)
    return opted_in, excluded_opt_out


def create_segment(user: User, *, name: str, skills=None, location: str = "") -> Segment:
    if user.role not in (User.Role.ADMIN, User.Role.RECRUITER):
        raise PermissionDenied("Only recruiters or admins can create segments.")
    return Segment.objects.create(
        name=name.strip(),
        skills_json=normalize_skills(skills or []),
        location=" ".join((location or "").strip().split()),
        created_by=user,
    )


def list_segments_for_user(user: User):
    if user.role == User.Role.ADMIN:
        return Segment.objects.select_related("created_by").all()
    if user.role == User.Role.RECRUITER:
        return Segment.objects.select_related("created_by").filter(created_by=user)
    raise PermissionDenied("Only recruiters or admins can view segments.")


def create_campaign(user: User, data: dict) -> Campaign:
    if user.role not in (User.Role.ADMIN, User.Role.RECRUITER):
        raise PermissionDenied("Only recruiters or admins can create campaigns.")
    segment = get_object_or_404(Segment, pk=data["segmentId"])
    _check_segment_access(user, segment)
    job = None
    if data.get("jobId"):
        job = get_object_or_404(Job, pk=data["jobId"])
        if user.role == User.Role.RECRUITER and job.recruiter_id != user.id:
            raise PermissionDenied("You can only link campaigns to your own jobs.")
    return Campaign.objects.create(
        segment=segment,
        job=job,
        name=data["name"].strip(),
        subject=data["subject"].strip(),
        body=data["body"].strip(),
        status=Campaign.Status.DRAFT,
        created_by=user,
    )


def list_campaigns_for_user(user: User):
    qs = Campaign.objects.select_related("segment", "job", "created_by", "approved_by").prefetch_related(
        "events"
    )
    if user.role == User.Role.ADMIN:
        return qs.all()
    if user.role == User.Role.RECRUITER:
        return qs.filter(created_by=user)
    raise PermissionDenied("Only recruiters or admins can view campaigns.")


def approve_campaign(user: User, campaign_id) -> Campaign:
    campaign = get_object_or_404(Campaign, pk=campaign_id)
    _check_campaign_access(user, campaign)
    if campaign.status != Campaign.Status.DRAFT:
        raise ValidationError({"detail": f"Only DRAFT campaigns can be approved (current: {campaign.status})."})
    campaign.status = Campaign.Status.APPROVED
    campaign.approved_by = user
    campaign.approved_at = timezone.now()
    campaign.save(update_fields=["status", "approved_by", "approved_at"])
    return campaign


def reject_campaign(user: User, campaign_id) -> Campaign:
    campaign = get_object_or_404(Campaign, pk=campaign_id)
    _check_campaign_access(user, campaign)
    if campaign.status != Campaign.Status.DRAFT:
        raise ValidationError({"detail": f"Only DRAFT campaigns can be rejected (current: {campaign.status})."})
    campaign.status = Campaign.Status.REJECTED
    campaign.approved_by = user
    campaign.approved_at = timezone.now()
    campaign.save(update_fields=["status", "approved_by", "approved_at"])
    return campaign


def send_campaign(user: User, campaign_id) -> dict:
    """Send an APPROVED campaign to opted-in candidates ONLY.

    Re-checks marketing_opt_in at send time so opted-out candidates are always excluded.
    """
    campaign = get_object_or_404(Campaign.objects.select_related("segment"), pk=campaign_id)
    _check_campaign_access(user, campaign)
    if campaign.status != Campaign.Status.APPROVED or not campaign.approved_by_id or not campaign.approved_at:
        raise ValidationError({"detail": "Campaign must be APPROVED by a recruiter/admin before sending."})

    all_matching = list(_matching_candidates_qs(campaign.segment))
    sent_count = 0
    skipped_opt_out = 0
    failed_count = 0

    for candidate in all_matching:
        if CampaignEvent.objects.filter(campaign=campaign, candidate=candidate).exists():
            continue
        if not candidate.marketing_opt_in:
            CampaignEvent.objects.create(
                campaign=campaign,
                candidate=candidate,
                event_type=CampaignEvent.EventType.SKIPPED_OPT_OUT,
                recipient_email="",
                detail="Excluded because candidate has not opted into marketing.",
            )
            skipped_opt_out += 1
            continue

        try:
            send_mail(
                subject=campaign.subject,
                message=campaign.body,
                from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@hireflow.local"),
                recipient_list=[candidate.user.email],
                fail_silently=False,
            )
            CampaignEvent.objects.create(
                campaign=campaign,
                candidate=candidate,
                event_type=CampaignEvent.EventType.SENT,
                recipient_email=candidate.user.email,
                detail="Sent to opted-in candidate.",
            )
            sent_count += 1
        except Exception as exc:
            CampaignEvent.objects.create(
                campaign=campaign,
                candidate=candidate,
                event_type=CampaignEvent.EventType.FAILED,
                recipient_email=candidate.user.email,
                detail=type(exc).__name__,
            )
            failed_count += 1

    with transaction.atomic():
        campaign.status = Campaign.Status.SENT
        campaign.sent_at = timezone.now()
        campaign.save(update_fields=["status", "sent_at"])

    return {
        "campaign_id": str(campaign.id),
        "status": campaign.status,
        "sent_count": sent_count,
        "skipped_opt_out": skipped_opt_out,
        "failed_count": failed_count,
    }
