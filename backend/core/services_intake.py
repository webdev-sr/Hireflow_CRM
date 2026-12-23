"""Candidate intake, normalization, duplicate detection, CSV import, and webhook services."""
import csv
import hashlib
import hmac
import io
import json
import logging
import uuid
from kombu.exceptions import KombuError
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rapidfuzz import fuzz
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import CandidateProfile, CandidateSkill, DuplicateCandidate, Skill, User, WebhookEvent
from .normalization import normalize_email, normalize_name, normalize_phone, normalize_skills

log = logging.getLogger(__name__)
FUZZY_NAME_THRESHOLD = 85.0
REVIEW_STATUSES = (
    DuplicateCandidate.ReviewStatus.CONFIRMED_DUPLICATE,
    DuplicateCandidate.ReviewStatus.NOT_DUPLICATE,
    DuplicateCandidate.ReviewStatus.DISMISSED,
)


class WebhookConfigError(Exception):
    """Raised when webhook secret is not configured."""


class InvalidWebhookSignatureError(Exception):
    """Raised when webhook HMAC verification fails."""


def _canonical_pair(a: CandidateProfile, b: CandidateProfile):
    return (a, b) if str(a.id) < str(b.id) else (b, a)


def _record_duplicate(
    cand_x: CandidateProfile,
    cand_y: CandidateProfile,
    similarity: float,
    matched_fields: list[str],
    reason: str,
) -> bool:
    """Create or strengthen a duplicate review item. Never auto-deletes or merges."""
    cand_a, cand_b = _canonical_pair(cand_x, cand_y)
    existing = DuplicateCandidate.objects.filter(candidate_a=cand_a, candidate_b=cand_b).first()
    if existing:
        merged_fields = sorted(set(existing.matched_fields) | set(matched_fields))
        if similarity > existing.similarity or merged_fields != sorted(existing.matched_fields):
            existing.similarity = max(existing.similarity, similarity)
            existing.matched_fields = merged_fields
            existing.reason = reason
            existing.save(update_fields=["similarity", "matched_fields", "reason"])
        return False
    DuplicateCandidate.objects.create(
        candidate_a=cand_a,
        candidate_b=cand_b,
        similarity=round(similarity, 1),
        matched_fields=sorted(set(matched_fields)),
        reason=reason,
        review_status=DuplicateCandidate.ReviewStatus.PENDING,
    )
    return True


def detect_duplicates_for_candidate(candidate: CandidateProfile) -> list[DuplicateCandidate]:
    """Check exact email/phone and fuzzy name (RapidFuzz) against other candidates."""
    created_items = []
    email = normalize_email(candidate.user.email)
    phone = candidate.normalized_phone or ""
    name = (candidate.full_name or "").strip().lower()

    others = (
        CandidateProfile.objects.select_related("user")
        .exclude(id=candidate.id)
    )
    for other in others:
        matched_fields = []
        best_score = 0.0
        reasons = []

        other_email = normalize_email(other.user.email)
        if email and other_email and email == other_email:
            matched_fields.append("email")
            best_score = 100.0
            reasons.append("Exact email match")

        other_phone = other.normalized_phone or ""
        if phone and other_phone and phone == other_phone:
            matched_fields.append("normalized_phone")
            best_score = 100.0
            reasons.append("Exact normalized phone match")

        other_name = (other.full_name or "").strip().lower()
        if len(name) >= 3 and len(other_name) >= 3:
            ratio = float(fuzz.token_sort_ratio(name, other_name))
            if ratio >= FUZZY_NAME_THRESHOLD:
                matched_fields.append("full_name")
                best_score = max(best_score, ratio)
                reasons.append(f"Fuzzy name match ({ratio:.1f}%)")

        if matched_fields:
            created = _record_duplicate(
                candidate,
                other,
                best_score,
                matched_fields,
                "; ".join(reasons),
            )
            if created:
                cand_a, cand_b = _canonical_pair(candidate, other)
                created_items.append(
                    DuplicateCandidate.objects.get(candidate_a=cand_a, candidate_b=cand_b)
                )
    return created_items


def get_candidate_profile(user: User) -> CandidateProfile:
    if user.role != User.Role.CANDIDATE:
        raise PermissionDenied("Only candidates have a candidate profile.")
    profile, _ = CandidateProfile.objects.get_or_create(user=user)
    return profile


def sync_candidate_skills(
    profile: CandidateProfile,
    skills: list[str],
    *,
    source: str = CandidateSkill.Source.PROFILE,
    replace: bool = True,
) -> list[str]:
    normalized = normalize_skills(skills)
    skill_objs = []
    for name in normalized:
        skill, _ = Skill.objects.get_or_create(normalized_name=name, defaults={"name": name})
        skill_objs.append(skill)
    skill_ids = {s.id for s in skill_objs}
    if replace:
        CandidateSkill.objects.filter(candidate=profile).exclude(skill_id__in=skill_ids).delete()
    for skill in skill_objs:
        CandidateSkill.objects.get_or_create(
            candidate=profile,
            skill=skill,
            defaults={"source": source},
        )
    return normalized


def update_candidate_profile(user: User, data: dict) -> CandidateProfile:
    profile = get_candidate_profile(user)
    if "full_name" in data:
        profile.full_name = normalize_name(data["full_name"])
    if "phone" in data:
        raw_phone = (data["phone"] or "").strip()
        try:
            profile.normalized_phone = normalize_phone(raw_phone)
        except ValueError as exc:
            raise ValidationError({"phone": [str(exc)]})
        profile.phone = raw_phone
    if "location" in data:
        profile.location = " ".join((data["location"] or "").strip().split())
    if "marketing_opt_in" in data:
        profile.marketing_opt_in = bool(data["marketing_opt_in"])
    profile.save()
    if "skills" in data:
        try:
            sync_candidate_skills(
                profile,
                normalize_skills(data["skills"]),
                source=CandidateSkill.Source.PROFILE,
                replace=True,
            )
        except ValueError as exc:
            raise ValidationError({"skills": [str(exc)]})
        from .tasks import recalculate_candidate_matches_task
        try:
            recalculate_candidate_matches_task.delay(str(profile.id))
        except (KombuError, OSError) as exc:
            log.warning("Could not enqueue candidate rematch task: %s", type(exc).__name__)
    detect_duplicates_for_candidate(profile)
    return profile


def _create_imported_candidate(
    *,
    email: str,
    full_name: str,
    raw_phone: str,
    normalized_phone: str,
    location: str,
    skills: list[str],
    source: str,
) -> tuple[CandidateProfile, int]:
    """Create a candidate user + profile inside an atomic block and flag duplicates."""
    skill_source = (
        CandidateSkill.Source.CSV_IMPORT
        if source == CandidateProfile.Source.CSV_IMPORT
        else CandidateSkill.Source.CAREER_WEBHOOK
    )
    with transaction.atomic():
        user = User(
            email=email,
            role=User.Role.CANDIDATE,
            is_active=True,
            is_staff=False,
        )
        user.set_unusable_password()
        user.save()
        profile = CandidateProfile.objects.create(
            user=user,
            full_name=full_name,
            phone=raw_phone,
            normalized_phone=normalized_phone,
            location=location,
            source=source,
        )
        if skills:
            sync_candidate_skills(profile, skills, source=skill_source, replace=True)
    flagged = detect_duplicates_for_candidate(profile)
    return profile, len(flagged)


def _clean_candidate_row(row: dict) -> dict:
    raw_email = row.get("email") or ""
    email = normalize_email(raw_email)
    if not email:
        raise ValueError("Email is required.")
    try:
        validate_email(email)
    except DjangoValidationError as exc:
        raise ValueError("Invalid email address.") from exc

    raw_name = row.get("full_name") or row.get("name") or ""
    full_name = normalize_name(raw_name)

    raw_phone = (row.get("phone") or "").strip()
    normalized_phone = normalize_phone(raw_phone) if raw_phone else ""

    location = " ".join((row.get("location") or "").strip().split())
    skills = normalize_skills(row.get("skills") or "")

    return {
        "email": email,
        "full_name": full_name,
        "raw_phone": raw_phone,
        "normalized_phone": normalized_phone,
        "location": location,
        "skills": skills,
    }


def import_candidates_csv(csv_content: str) -> dict:
    """Validate and import candidates row-by-row; one bad row never fails the file."""
    reader = csv.DictReader(io.StringIO(csv_content))
    if not reader.fieldnames:
        raise ValidationError({"file": ["CSV file is empty or missing a header row."]})

    normalized_headers = [h.strip().lower() for h in reader.fieldnames if h]
    if "email" not in normalized_headers:
        raise ValidationError({"file": ["CSV header must include an 'email' column."]})

    report = {
        "total_rows": 0,
        "created_count": 0,
        "failed_count": 0,
        "duplicate_flags_created": 0,
        "errors": [],
        "created": [],
    }

    for index, raw_row in enumerate(reader, start=2):  # header is row 1
        row = {(k.strip().lower() if k else ""): (v or "").strip() for k, v in raw_row.items()}
        if not any(row.values()):
            continue
        report["total_rows"] += 1
        raw_email = row.get("email", "")
        try:
            cleaned = _clean_candidate_row(row)
        except ValueError as exc:
            report["failed_count"] += 1
            report["errors"].append({"row": index, "email": raw_email, "error": str(exc)})
            continue

        if User.objects.filter(email=cleaned["email"]).exists():
            report["failed_count"] += 1
            report["errors"].append({
                "row": index,
                "email": cleaned["email"],
                "error": "Email already exists; skipped without modifying existing record.",
            })
            continue

        try:
            profile, flags = _create_imported_candidate(
                **cleaned,
                source=CandidateProfile.Source.CSV_IMPORT,
            )
            report["created_count"] += 1
            report["duplicate_flags_created"] += flags
            report["created"].append({
                "id": str(profile.id),
                "email": profile.user.email,
                "full_name": profile.full_name,
                "normalized_phone": profile.normalized_phone,
                "skills": cleaned["skills"],
                "duplicate_flags_created": flags,
            })
        except IntegrityError:
            report["failed_count"] += 1
            report["errors"].append({
                "row": index,
                "email": cleaned["email"],
                "error": "Email already exists; skipped without modifying existing record.",
            })
        except Exception as exc:
            report["failed_count"] += 1
            report["errors"].append({"row": index, "email": cleaned["email"], "error": str(exc)})

    return report


def verify_hmac_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    if not signature_header or not secret:
        return False
    supplied = signature_header.strip()
    if supplied.lower().startswith("sha256="):
        supplied = supplied[7:].strip()
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.lower(), supplied.lower())


def process_career_webhook(
    *,
    raw_body: bytes,
    signature_header: str,
    idempotency_key: str,
    source: str = "CAREER_PAGE",
) -> tuple[dict, int]:
    """Verify HMAC signature, enforce idempotency, normalize, and detect duplicates."""
    secret = getattr(settings, "CAREER_WEBHOOK_SECRET", "")
    if not secret:
        raise WebhookConfigError("Career webhook secret is not configured.")

    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        if not isinstance(payload, dict):
            payload = {"_raw": payload}
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = {}

    if not verify_hmac_signature(raw_body, signature_header, secret):
        rejected_key = f"rejected-{uuid.uuid4().hex}"
        WebhookEvent.objects.create(
            source=source,
            payload_json=payload,
            signature_valid=False,
            idempotency_key=rejected_key,
            status=WebhookEvent.Status.REJECTED,
            error_message="Invalid HMAC signature.",
            processed_at=timezone.now(),
        )
        raise InvalidWebhookSignatureError("Invalid webhook signature.")

    key = (idempotency_key or payload.get("idempotency_key") or "").strip()
    if not key:
        raise ValidationError({"detail": "Idempotency key is required (X-Idempotency-Key header)."})

    existing_event = WebhookEvent.objects.filter(idempotency_key=key).first()
    if existing_event:
        return (
            {
                "status": "duplicate_ignored",
                "idempotency_key": key,
                "event_id": str(existing_event.id),
            },
            200,
        )

    try:
        event = WebhookEvent.objects.create(
            source=source,
            payload_json=payload,
            signature_valid=True,
            idempotency_key=key,
            status=WebhookEvent.Status.RECEIVED,
        )
    except IntegrityError:
        existing_event = WebhookEvent.objects.get(idempotency_key=key)
        return (
            {
                "status": "duplicate_ignored",
                "idempotency_key": key,
                "event_id": str(existing_event.id),
            },
            200,
        )

    try:
        cleaned = _clean_candidate_row(payload)
    except ValueError as exc:
        event.status = WebhookEvent.Status.FAILED
        event.error_message = str(exc)
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "error_message", "processed_at"])
        raise ValidationError({"detail": str(exc)})

    existing_user = User.objects.filter(email=cleaned["email"]).select_related("candidate_profile").first()
    if existing_user:
        event.status = WebhookEvent.Status.PROCESSED
        event.error_message = "Candidate email already exists; record kept unchanged."
        event.processed_at = timezone.now()
        event.save(update_fields=["status", "error_message", "processed_at"])
        profile = getattr(existing_user, "candidate_profile", None)
        return (
            {
                "status": "existing_candidate",
                "event_id": str(event.id),
                "idempotency_key": key,
                "candidate_id": str(profile.id) if profile else None,
            },
            200,
        )

    profile, flags = _create_imported_candidate(
        **cleaned,
        source=CandidateProfile.Source.CAREER_WEBHOOK,
    )
    event.status = WebhookEvent.Status.PROCESSED
    event.processed_at = timezone.now()
    event.save(update_fields=["status", "processed_at"])
    return (
        {
            "status": "processed",
            "event_id": str(event.id),
            "idempotency_key": key,
            "candidate_id": str(profile.id),
            "duplicate_flags_created": flags,
        },
        201,
    )


def list_duplicate_candidates(review_status: str | None = None):
    qs = DuplicateCandidate.objects.select_related(
        "candidate_a",
        "candidate_a__user",
        "candidate_b",
        "candidate_b__user",
        "reviewed_by",
    )
    if review_status and review_status.upper() in DuplicateCandidate.ReviewStatus.values:
        qs = qs.filter(review_status=review_status.upper())
    return qs


def review_duplicate_candidate(admin_user: User, duplicate_id, new_status: str) -> DuplicateCandidate:
    if admin_user.role != User.Role.ADMIN:
        raise PermissionDenied("Only admins can review duplicate candidates.")
    if new_status not in REVIEW_STATUSES:
        raise ValidationError({"review_status": ["Invalid review status."]})
    item = get_object_or_404(DuplicateCandidate, pk=duplicate_id)
    item.review_status = new_status
    item.reviewed_by = admin_user
    item.reviewed_at = timezone.now()
    item.save(update_fields=["review_status", "reviewed_by", "reviewed_at"])
    return item
