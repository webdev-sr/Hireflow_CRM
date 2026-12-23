import uuid
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, role="CANDIDATE", **extra_fields):
        if not email or not email.strip():
            raise ValueError("Email is required.")
        email = email.strip().lower()
        if role not in User.Role.values:
            raise ValueError(f"Invalid role: {role}")
        extra_fields.setdefault("is_active", True)
        if role == User.Role.ADMIN:
            extra_fields.setdefault("is_staff", True)
        user = self.model(email=email, role=role, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields["role"] = User.Role.ADMIN
        extra_fields["is_staff"] = True
        extra_fields["is_superuser"] = True
        extra_fields["is_active"] = True
        return self.create_user(email=email, password=password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        RECRUITER = "RECRUITER", "Recruiter"
        CANDIDATE = "CANDIDATE", "Candidate"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.CANDIDATE)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        db_table = "users"
        ordering = ["created_at"]

    def save(self, *args, **kwargs):
        if self.email:
            self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.email} ({self.role})"


class CandidateProfile(models.Model):
    class Source(models.TextChoices):
        SELF_REGISTER = "SELF_REGISTER", "Self register"
        CSV_IMPORT = "CSV_IMPORT", "CSV import"
        CAREER_WEBHOOK = "CAREER_WEBHOOK", "Career webhook"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="candidate_profile")
    full_name = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    normalized_phone = models.CharField(max_length=30, blank=True, db_index=True)
    location = models.CharField(max_length=150, blank=True)
    source = models.CharField(max_length=40, choices=Source.choices, default=Source.SELF_REGISTER)
    marketing_opt_in = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "candidate_profiles"

    def __str__(self):
        return self.full_name or self.user.email


class RecruiterProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="recruiter_profile")
    full_name = models.CharField(max_length=150, blank=True)
    department = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "recruiter_profiles"

    def __str__(self):
        return self.full_name or self.user.email


class Skill(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, unique=True)
    normalized_name = models.CharField(max_length=100, unique=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "skills"
        ordering = ["normalized_name"]

    def save(self, *args, **kwargs):
        self.normalized_name = (self.normalized_name or self.name or "").strip().lower()
        self.name = (self.name or self.normalized_name).strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.normalized_name


class CandidateSkill(models.Model):
    class Source(models.TextChoices):
        PROFILE = "PROFILE", "Profile"
        CSV_IMPORT = "CSV_IMPORT", "CSV import"
        CAREER_WEBHOOK = "CAREER_WEBHOOK", "Career webhook"
        RESUME_PARSED = "RESUME_PARSED", "Resume parsed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    candidate = models.ForeignKey(
        CandidateProfile, on_delete=models.CASCADE, related_name="candidate_skills"
    )
    skill = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="candidate_links")
    source = models.CharField(max_length=30, choices=Source.choices, default=Source.PROFILE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "candidate_skills"
        constraints = [
            models.UniqueConstraint(fields=["candidate", "skill"], name="unique_candidate_skill"),
        ]

    def __str__(self):
        return f"{self.candidate_id} -> {self.skill.normalized_name}"


class Job(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"
        CLOSED = "CLOSED", "Closed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recruiter = models.ForeignKey(User, on_delete=models.CASCADE, related_name="jobs")
    title = models.CharField(max_length=200)
    location = models.CharField(max_length=100, blank=True)
    experience = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    closing_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "jobs"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "closing_date"], name="idx_job_status_closing"),
        ]

    def __str__(self):
        return self.title


class JobSkill(models.Model):
    class Importance(models.TextChoices):
        REQUIRED = "REQUIRED", "Required"
        PREFERRED = "PREFERRED", "Preferred"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="job_skills")
    skill = models.ForeignKey(Skill, on_delete=models.CASCADE, related_name="job_links")
    importance = models.CharField(
        max_length=20, choices=Importance.choices, default=Importance.REQUIRED
    )
    weight = models.FloatField(default=1.0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "job_skills"
        constraints = [
            models.UniqueConstraint(fields=["job", "skill"], name="unique_job_skill"),
        ]

    def __str__(self):
        return f"{self.job_id} -> {self.skill.normalized_name} ({self.importance})"


class Resume(models.Model):
    class ParseStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        OK = "OK", "OK"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    candidate = models.ForeignKey(
        CandidateProfile, on_delete=models.CASCADE, related_name="resumes"
    )
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120)
    file_size = models.PositiveIntegerField()
    file_path = models.CharField(max_length=500)
    extracted_text = models.TextField(blank=True)
    parse_status = models.CharField(
        max_length=10, choices=ParseStatus.choices, default=ParseStatus.PENDING
    )
    parsed_json = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "resumes"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.original_filename} ({self.candidate_id})"


class Application(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted"
        UNDER_REVIEW = "UNDER_REVIEW", "Under review"
        SHORTLISTED = "SHORTLISTED", "Shortlisted"
        INTERVIEW_SCHEDULED = "INTERVIEW_SCHEDULED", "Interview scheduled"
        INTERVIEW_COMPLETED = "INTERVIEW_COMPLETED", "Interview completed"
        OFFERED = "OFFERED", "Offered"
        HIRED = "HIRED", "Hired"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="applications")
    candidate = models.ForeignKey(CandidateProfile, on_delete=models.CASCADE, related_name="applications")
    resume_file = models.ForeignKey(
        Resume,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        db_column="resume_id",
        related_name="applications",
    )
    name = models.CharField(max_length=150)
    email = models.EmailField()
    phone = models.CharField(max_length=30, blank=True)
    resume = models.TextField()
    parsed = models.JSONField(null=True)
    parse_status = models.CharField(max_length=10, default="FAILED")
    status = models.CharField(max_length=30, choices=Status.choices, default=Status.SUBMITTED)
    source = models.CharField(max_length=30, default="WEB")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "applications"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["job", "candidate"], name="one_application_per_candidate_job"),
            models.UniqueConstraint(fields=["job", "email"], name="one_application_per_job"),
        ]
        indexes = [
            models.Index(fields=["status", "job"], name="idx_app_status_job"),
        ]

    def __str__(self):
        return f"{self.email} -> {self.job.title}"


class ApplicationStatusHistory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, related_name="status_history"
    )
    changed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="status_changes",
    )
    old_status = models.CharField(max_length=30, blank=True)
    new_status = models.CharField(max_length=30)
    note = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "application_status_history"
        ordering = ["created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("ApplicationStatusHistory rows are immutable.")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.application_id}: {self.old_status} -> {self.new_status}"


class MatchResult(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, related_name="match_results"
    )
    score = models.FloatField()
    matched_skills_json = models.JSONField(default=list)
    algorithm_version = models.CharField(max_length=20, default="v1.0")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "match_results"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["application", "-created_at"], name="idx_match_app_created"),
        ]

    def __str__(self):
        return f"{self.application_id}: {self.score}% ({self.algorithm_version})"


class Interview(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, related_name="interviews"
    )
    round_name = models.CharField(max_length=100)
    round_number = models.PositiveIntegerField(default=1)
    scheduled_at = models.DateTimeField(db_index=True)
    duration_minutes = models.PositiveIntegerField(default=45)
    location_or_link = models.CharField(max_length=300, blank=True)
    interviewer_name = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_interviews",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "interviews"
        ordering = ["scheduled_at"]

    def __str__(self):
        return f"{self.round_name} (#{self.round_number}) for {self.application_id}"


class InterviewFeedback(models.Model):
    class Recommendation(models.TextChoices):
        STRONG_YES = "STRONG_YES", "Strong yes"
        YES = "YES", "Yes"
        NEUTRAL = "NEUTRAL", "Neutral"
        NO = "NO", "No"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    interview = models.ForeignKey(
        Interview, on_delete=models.CASCADE, related_name="feedback"
    )
    submitted_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="submitted_feedback",
    )
    rating = models.PositiveSmallIntegerField()
    recommendation = models.CharField(max_length=20, choices=Recommendation.choices)
    strengths = models.TextField(blank=True)
    concerns = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "interview_feedback"
        ordering = ["created_at"]

    def __str__(self):
        return f"Feedback {self.rating}/5 ({self.recommendation}) on {self.interview_id}"


class AIOutput(models.Model):
    class OutputType(models.TextChoices):
        ACKNOWLEDGEMENT = "ACKNOWLEDGEMENT", "Acknowledgement email"
        SHORTLIST = "SHORTLIST", "Shortlist email"
        REJECTION = "REJECTION", "Rejection email"
        INTERVIEW_INVITE = "INTERVIEW_INVITE", "Interview invite email"
        JOB_DESCRIPTION = "JOB_DESCRIPTION", "Job description"
        FEEDBACK_SUMMARY = "FEEDBACK_SUMMARY", "Feedback summary"

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    EMAIL_TYPES = (
        OutputType.ACKNOWLEDGEMENT,
        OutputType.SHORTLIST,
        OutputType.REJECTION,
        OutputType.INTERVIEW_INVITE,
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    output_type = models.CharField(max_length=30, choices=OutputType.choices)
    application = models.ForeignKey(
        Application,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_outputs",
    )
    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ai_outputs",
    )
    content_json = models.JSONField(default=dict)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_ai_outputs",
    )
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_ai_outputs",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "ai_outputs"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.output_type} [{self.status}]"


class EmailQueue(models.Model):
    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        SENT = "SENT", "Sent"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ai_output = models.ForeignKey(
        AIOutput,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="queued_emails",
    )
    recipient_email = models.EmailField()
    subject = models.CharField(max_length=255)
    body = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "email_queue"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.recipient_email}: {self.subject} [{self.status}]"


class WebhookDelivery(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        RETRYING = "RETRYING", "Retrying"
        DELIVERED = "DELIVERED", "Delivered"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    webhook_event = models.ForeignKey(
        "WebhookEvent",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="deliveries",
    )
    target_url = models.URLField(max_length=500)
    event_type = models.CharField(max_length=80)
    payload_json = models.JSONField(default=dict)
    signature = models.CharField(max_length=150, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=3)
    last_http_status = models.PositiveIntegerField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "webhook_deliveries"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.event_type} -> {self.target_url} [{self.status}]"


class AutomationLog(models.Model):
    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"
        SKIPPED = "SKIPPED", "Skipped"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    task_name = models.CharField(max_length=120, db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices)
    duration_ms = models.PositiveIntegerField(default=0)
    summary = models.CharField(max_length=255, blank=True)
    details_json = models.JSONField(default=dict)
    related_object_type = models.CharField(max_length=60, blank=True, db_index=True)
    related_object_id = models.CharField(max_length=120, blank=True, db_index=True)
    error_message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "automation_logs"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.task_name} [{self.status}] ({self.duration_ms}ms)"


class DuplicateCandidate(models.Model):
    class ReviewStatus(models.TextChoices):
        PENDING = "PENDING", "Pending review"
        CONFIRMED_DUPLICATE = "CONFIRMED_DUPLICATE", "Confirmed duplicate"
        NOT_DUPLICATE = "NOT_DUPLICATE", "Not a duplicate"
        DISMISSED = "DISMISSED", "Dismissed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    candidate_a = models.ForeignKey(
        CandidateProfile, on_delete=models.CASCADE, related_name="duplicates_as_a"
    )
    candidate_b = models.ForeignKey(
        CandidateProfile, on_delete=models.CASCADE, related_name="duplicates_as_b"
    )
    similarity = models.FloatField()
    matched_fields = models.JSONField(default=list)
    reason = models.CharField(max_length=255, blank=True)
    review_status = models.CharField(
        max_length=25, choices=ReviewStatus.choices, default=ReviewStatus.PENDING
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reviewed_duplicates",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "duplicate_candidates"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["candidate_a", "candidate_b"], name="unique_duplicate_pair"
            ),
        ]

    def __str__(self):
        return f"{self.candidate_a_id} <-> {self.candidate_b_id} ({self.similarity}%)"


class WebhookEvent(models.Model):
    class Status(models.TextChoices):
        RECEIVED = "RECEIVED", "Received"
        PROCESSED = "PROCESSED", "Processed"
        REJECTED = "REJECTED", "Rejected"
        DUPLICATE_IGNORED = "DUPLICATE_IGNORED", "Duplicate ignored"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=50, default="CAREER_PAGE")
    payload_json = models.JSONField(default=dict)
    signature_valid = models.BooleanField(default=False)
    idempotency_key = models.CharField(max_length=128, unique=True)
    status = models.CharField(max_length=25, choices=Status.choices, default=Status.RECEIVED)
    error_message = models.TextField(blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "webhook_events"
        ordering = ["-received_at"]

    def __str__(self):
        return f"{self.source} [{self.idempotency_key}] {self.status}"


class Segment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    skills_json = models.JSONField(default=list)
    location = models.CharField(max_length=150, blank=True)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_segments"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "segments"
        ordering = ["-created_at"]

    def __str__(self):
        return self.name


class Campaign(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        APPROVED = "APPROVED", "Approved"
        SENT = "SENT", "Sent"
        REJECTED = "REJECTED", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    segment = models.ForeignKey(Segment, on_delete=models.CASCADE, related_name="campaigns")
    job = models.ForeignKey(Job, on_delete=models.SET_NULL, null=True, blank=True, related_name="campaigns")
    name = models.CharField(max_length=150)
    subject = models.CharField(max_length=255)
    body = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    created_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="created_campaigns"
    )
    approved_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_campaigns"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "campaigns"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} [{self.status}]"


class CampaignEvent(models.Model):
    class EventType(models.TextChoices):
        SENT = "SENT", "Sent"
        SKIPPED_OPT_OUT = "SKIPPED_OPT_OUT", "Skipped (opted out)"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="events")
    candidate = models.ForeignKey(
        CandidateProfile, on_delete=models.CASCADE, related_name="campaign_events"
    )
    event_type = models.CharField(max_length=25, choices=EventType.choices)
    recipient_email = models.EmailField(blank=True)
    detail = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "campaign_events"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["campaign", "candidate"], name="unique_campaign_candidate_event"),
        ]

    def __str__(self):
        return f"{self.campaign_id} -> {self.candidate_id} [{self.event_type}]"
