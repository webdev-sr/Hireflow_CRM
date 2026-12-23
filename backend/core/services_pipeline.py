"""Single service enforcing hiring pipeline transitions, interviews, and feedback."""
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Application, ApplicationStatusHistory, Interview, InterviewFeedback, User

S = Application.Status

TERMINAL_STATUSES = {S.HIRED, S.REJECTED, S.WITHDRAWN}

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    S.SUBMITTED: {S.UNDER_REVIEW, S.SHORTLISTED, S.REJECTED, S.WITHDRAWN},
    S.UNDER_REVIEW: {S.SHORTLISTED, S.REJECTED, S.WITHDRAWN},
    S.SHORTLISTED: {S.UNDER_REVIEW, S.INTERVIEW_SCHEDULED, S.REJECTED, S.WITHDRAWN},
    S.INTERVIEW_SCHEDULED: {S.INTERVIEW_COMPLETED, S.REJECTED, S.WITHDRAWN},
    S.INTERVIEW_COMPLETED: {S.INTERVIEW_SCHEDULED, S.OFFERED, S.REJECTED, S.WITHDRAWN},
    S.OFFERED: {S.HIRED, S.REJECTED, S.WITHDRAWN},
    S.HIRED: set(),
    S.REJECTED: set(),
    S.WITHDRAWN: set(),
}

PIPELINE_ORDER = [
    S.SUBMITTED,
    S.UNDER_REVIEW,
    S.SHORTLISTED,
    S.INTERVIEW_SCHEDULED,
    S.INTERVIEW_COMPLETED,
    S.OFFERED,
    S.HIRED,
    S.REJECTED,
    S.WITHDRAWN,
]


def get_allowed_next_statuses(current_status: str, user_role: str) -> list[str]:
    allowed = ALLOWED_TRANSITIONS.get(current_status, set())
    if user_role == User.Role.CANDIDATE:
        return [S.WITHDRAWN] if S.WITHDRAWN in allowed else []
    if user_role in (User.Role.ADMIN, User.Role.RECRUITER):
        return [st for st in PIPELINE_ORDER if st in allowed and st != S.WITHDRAWN]
    return []


def transition_application_status(
    user: User,
    application_id,
    new_status: str,
    *,
    note: str = "",
) -> Application:
    """Validate role, ownership, and transition rules; write an immutable history row."""
    if new_status not in S.values:
        raise ValidationError({"detail": f"Invalid status '{new_status}'."})

    app = get_object_or_404(
        Application.objects.select_related("job", "candidate", "candidate__user"),
        pk=application_id,
    )

    if user.role == User.Role.CANDIDATE:
        if app.candidate.user_id != user.id:
            raise PermissionDenied("You can only withdraw your own applications.")
        if new_status != S.WITHDRAWN:
            raise PermissionDenied("Candidates can only withdraw their application.")
    elif user.role == User.Role.RECRUITER:
        if app.job.recruiter_id != user.id:
            raise PermissionDenied("You can only update applications for your own jobs.")
        if new_status == S.WITHDRAWN:
            raise PermissionDenied("Only the candidate can withdraw an application.")
    elif user.role == User.Role.ADMIN:
        if new_status == S.WITHDRAWN:
            raise PermissionDenied("Only the candidate can withdraw an application.")
    else:
        raise PermissionDenied("Not authorized to change application status.")

    old_status = app.status
    allowed = ALLOWED_TRANSITIONS.get(old_status, set())
    if new_status not in allowed:
        raise ValidationError(
            {"detail": f"Cannot transition from {old_status} to {new_status}."}
        )

    history_note = (note or "").strip() or (
        "Application withdrawn by candidate."
        if new_status == S.WITHDRAWN
        else f"Status changed from {old_status} to {new_status}."
    )
    with transaction.atomic():
        app.status = new_status
        app.save(update_fields=["status"])
        history = ApplicationStatusHistory.objects.create(
            application=app,
            changed_by=user,
            old_status=old_status,
            new_status=new_status,
            note=history_note[:255],
        )
        from .services_automation import queue_status_change_automation
        transaction.on_commit(lambda: queue_status_change_automation(app, history))
    return app


def _check_reviewer_access(user: User, app: Application) -> None:
    if user.role == User.Role.ADMIN:
        return
    if user.role == User.Role.RECRUITER and app.job.recruiter_id == user.id:
        return
    raise PermissionDenied("You do not have permission to manage interviews for this application.")


def list_interviews_for_user(user: User, application_id):
    app = get_object_or_404(
        Application.objects.select_related("job", "candidate", "candidate__user"),
        pk=application_id,
    )
    if user.role == User.Role.CANDIDATE and app.candidate.user_id != user.id:
        raise PermissionDenied("You cannot view interviews for another candidate's application.")
    if user.role == User.Role.RECRUITER and app.job.recruiter_id != user.id:
        raise PermissionDenied("You cannot view interviews for another recruiter's job.")
    return Interview.objects.filter(application=app).prefetch_related("feedback__submitted_by")


def schedule_interview(user: User, application_id, data: dict) -> Interview:
    app = get_object_or_404(Application.objects.select_related("job"), pk=application_id)
    _check_reviewer_access(user, app)
    if app.status in TERMINAL_STATUSES:
        raise ValidationError({"detail": f"Cannot schedule an interview when application is {app.status}."})

    next_round = data.get("round_number") or (
        Interview.objects.filter(application=app).count() + 1
    )
    with transaction.atomic():
        interview = Interview.objects.create(
            application=app,
            round_name=data["round_name"].strip(),
            round_number=next_round,
            scheduled_at=data["scheduled_at"],
            duration_minutes=data.get("duration_minutes", 45),
            location_or_link=(data.get("location_or_link") or "").strip(),
            interviewer_name=(data.get("interviewer_name") or "").strip(),
            status=Interview.Status.SCHEDULED,
            created_by=user,
        )
        if S.INTERVIEW_SCHEDULED in ALLOWED_TRANSITIONS.get(app.status, set()):
            transition_application_status(
                user,
                app.id,
                S.INTERVIEW_SCHEDULED,
                note=f"Scheduled interview round {next_round}: {interview.round_name}",
            )
    return interview


def update_interview(user: User, interview_id, data: dict) -> Interview:
    interview = get_object_or_404(
        Interview.objects.select_related("application", "application__job"),
        pk=interview_id,
    )
    _check_reviewer_access(user, interview.application)
    with transaction.atomic():
        for field in ("round_name", "round_number", "scheduled_at", "duration_minutes", "location_or_link", "interviewer_name", "status"):
            if field in data:
                setattr(interview, field, data[field])
        interview.save()
        if (
            data.get("status") == Interview.Status.COMPLETED
            and S.INTERVIEW_COMPLETED in ALLOWED_TRANSITIONS.get(interview.application.status, set())
        ):
            transition_application_status(
                user,
                interview.application.id,
                S.INTERVIEW_COMPLETED,
                note=f"Completed interview round {interview.round_number}: {interview.round_name}",
            )
    return interview


def submit_interview_feedback(user: User, interview_id, data: dict) -> InterviewFeedback:
    interview = get_object_or_404(
        Interview.objects.select_related("application", "application__job"),
        pk=interview_id,
    )
    _check_reviewer_access(user, interview.application)
    rating = data["rating"]
    if not (1 <= rating <= 5):
        raise ValidationError({"rating": ["Rating must be between 1 and 5."]})
    with transaction.atomic():
        fb = InterviewFeedback.objects.create(
            interview=interview,
            submitted_by=user,
            rating=rating,
            recommendation=data["recommendation"],
            strengths=(data.get("strengths") or "").strip(),
            concerns=(data.get("concerns") or "").strip(),
            notes=(data.get("notes") or "").strip(),
        )
        if data.get("mark_completed") and interview.status != Interview.Status.COMPLETED:
            interview.status = Interview.Status.COMPLETED
            interview.save(update_fields=["status"])
            if S.INTERVIEW_COMPLETED in ALLOWED_TRANSITIONS.get(interview.application.status, set()):
                transition_application_status(
                    user,
                    interview.application.id,
                    S.INTERVIEW_COMPLETED,
                    note=f"Completed interview round {interview.round_number}: {interview.round_name}",
                )
    return fb
