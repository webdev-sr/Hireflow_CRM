from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .matching import RECOMMENDED_THRESHOLD
from .models import (
    AIOutput,
    Application,
    ApplicationStatusHistory,
    AutomationLog,
    Campaign,
    CampaignEvent,
    CandidateProfile,
    DuplicateCandidate,
    EmailQueue,
    Interview,
    InterviewFeedback,
    Job,
    JobSkill,
    MatchResult,
    Resume,
    Segment,
    User,
    WebhookDelivery,
)
from .normalization import normalize_email
from .services import is_job_open_for_applications
from .services_pipeline import get_allowed_next_statuses


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.SerializerMethodField()
    phone = serializers.SerializerMethodField()
    department = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ["id", "email", "role", "is_active", "full_name", "phone", "department", "created_at"]
        read_only_fields = fields

    def get_full_name(self, obj):
        if obj.role == User.Role.CANDIDATE and hasattr(obj, "candidate_profile"):
            return obj.candidate_profile.full_name
        if obj.role == User.Role.RECRUITER and hasattr(obj, "recruiter_profile"):
            return obj.recruiter_profile.full_name
        return ""

    def get_phone(self, obj):
        if obj.role == User.Role.CANDIDATE and hasattr(obj, "candidate_profile"):
            return obj.candidate_profile.phone
        return ""

    def get_department(self, obj):
        if obj.role == User.Role.RECRUITER and hasattr(obj, "recruiter_profile"):
            return obj.recruiter_profile.department
        return ""


class EmailTokenObtainPairSerializer(TokenObtainPairSerializer):
    username_field = "email"

    def validate(self, attrs):
        if "email" in attrs:
            attrs["email"] = normalize_email(attrs["email"])
        data = super().validate(attrs)
        data["user"] = UserSerializer(self.user).data
        return data


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=8)
    full_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")

    def validate_email(self, value):
        return normalize_email(value)

    def validate_password(self, value):
        validate_password(value)
        return value


class CreateRecruiterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, min_length=8)
    full_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    department = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")

    def validate_email(self, value):
        return normalize_email(value)

    def validate_password(self, value):
        validate_password(value)
        return value


class RecruiterStatusSerializer(serializers.Serializer):
    is_active = serializers.BooleanField()


class JobWriteSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    location = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    experience = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    description = serializers.CharField(required=False, allow_blank=True, default="")
    status = serializers.ChoiceField(choices=Job.Status.choices, required=False, default=Job.Status.PUBLISHED)
    closing_date = serializers.DateField(required=False, allow_null=True, default=None)
    required = serializers.ListField(child=serializers.CharField(), allow_empty=False)
    preferred = serializers.ListField(child=serializers.CharField(), required=False, default=list)


class JobUpdateSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200, required=False)
    location = serializers.CharField(max_length=100, required=False, allow_blank=True)
    experience = serializers.CharField(max_length=100, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)
    status = serializers.ChoiceField(choices=Job.Status.choices, required=False)
    closing_date = serializers.DateField(required=False, allow_null=True)
    required = serializers.ListField(child=serializers.CharField(), allow_empty=False, required=False)
    preferred = serializers.ListField(child=serializers.CharField(), required=False)


class JobSerializer(serializers.ModelSerializer):
    recruiterId = serializers.UUIDField(source="recruiter_id", read_only=True)
    required = serializers.SerializerMethodField()
    preferred = serializers.SerializerMethodField()
    is_open = serializers.SerializerMethodField()

    class Meta:
        model = Job
        fields = [
            "id",
            "recruiterId",
            "title",
            "location",
            "experience",
            "description",
            "status",
            "closing_date",
            "is_open",
            "required",
            "preferred",
            "created_at",
        ]
        read_only_fields = fields

    def get_required(self, obj):
        return [l.skill.normalized_name for l in obj.job_skills.all() if l.importance == JobSkill.Importance.REQUIRED]

    def get_preferred(self, obj):
        return [l.skill.normalized_name for l in obj.job_skills.all() if l.importance == JobSkill.Importance.PREFERRED]

    def get_is_open(self, obj):
        return is_job_open_for_applications(obj)


class ResumeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Resume
        fields = [
            "id",
            "original_filename",
            "content_type",
            "file_size",
            "extracted_text",
            "parse_status",
            "created_at",
        ]
        read_only_fields = fields


class ApplicationStatusHistorySerializer(serializers.ModelSerializer):
    changed_by_email = serializers.SerializerMethodField()

    class Meta:
        model = ApplicationStatusHistory
        fields = ["id", "old_status", "new_status", "note", "changed_by_email", "created_at"]
        read_only_fields = fields

    def get_changed_by_email(self, obj):
        return obj.changed_by.email if obj.changed_by else None


class ApplicationCreateSerializer(serializers.Serializer):
    jobId = serializers.PrimaryKeyRelatedField(source="job", queryset=Job.objects.all())
    resumeId = serializers.UUIDField(required=False, allow_null=True, default=None)
    name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    resume = serializers.CharField(required=False, allow_blank=True, default="")

    def validate(self, attrs):
        if not attrs.get("resumeId") and not (attrs.get("resume") or "").strip():
            raise serializers.ValidationError({"resume": ["Upload a resume file or provide resume text."]})
        return attrs


class MatchResultSerializer(serializers.ModelSerializer):
    recommended = serializers.SerializerMethodField()
    rows = serializers.JSONField(source="matched_skills_json", read_only=True)

    class Meta:
        model = MatchResult
        fields = ["id", "score", "recommended", "algorithm_version", "rows", "created_at"]
        read_only_fields = fields

    def get_recommended(self, obj):
        return obj.score >= RECOMMENDED_THRESHOLD


class InterviewFeedbackSerializer(serializers.ModelSerializer):
    submitted_by_email = serializers.SerializerMethodField()

    class Meta:
        model = InterviewFeedback
        fields = [
            "id",
            "rating",
            "recommendation",
            "strengths",
            "concerns",
            "notes",
            "submitted_by_email",
            "created_at",
        ]
        read_only_fields = fields

    def get_submitted_by_email(self, obj):
        return obj.submitted_by.email if obj.submitted_by else None


class InterviewSerializer(serializers.ModelSerializer):
    feedback = serializers.SerializerMethodField()

    class Meta:
        model = Interview
        fields = [
            "id",
            "application_id",
            "round_name",
            "round_number",
            "scheduled_at",
            "duration_minutes",
            "location_or_link",
            "interviewer_name",
            "status",
            "feedback",
            "created_at",
        ]
        read_only_fields = fields

    def get_feedback(self, obj):
        request = self.context.get("request")
        if request and getattr(request.user, "role", None) == User.Role.CANDIDATE:
            return []
        return InterviewFeedbackSerializer(obj.feedback.all(), many=True).data


class InterviewCreateSerializer(serializers.Serializer):
    round_name = serializers.CharField(max_length=100)
    round_number = serializers.IntegerField(min_value=1, required=False)
    scheduled_at = serializers.DateTimeField()
    duration_minutes = serializers.IntegerField(min_value=15, max_value=480, required=False, default=45)
    location_or_link = serializers.CharField(max_length=300, required=False, allow_blank=True, default="")
    interviewer_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")


class InterviewUpdateSerializer(serializers.Serializer):
    round_name = serializers.CharField(max_length=100, required=False)
    round_number = serializers.IntegerField(min_value=1, required=False)
    scheduled_at = serializers.DateTimeField(required=False)
    duration_minutes = serializers.IntegerField(min_value=15, max_value=480, required=False)
    location_or_link = serializers.CharField(max_length=300, required=False, allow_blank=True)
    interviewer_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    status = serializers.ChoiceField(choices=Interview.Status.choices, required=False)


class InterviewFeedbackCreateSerializer(serializers.Serializer):
    rating = serializers.IntegerField(min_value=1, max_value=5)
    recommendation = serializers.ChoiceField(choices=InterviewFeedback.Recommendation.choices)
    strengths = serializers.CharField(required=False, allow_blank=True, default="")
    concerns = serializers.CharField(required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    mark_completed = serializers.BooleanField(required=False, default=False)


class ApplicationSerializer(serializers.ModelSerializer):
    jobId = serializers.UUIDField(source="job_id", read_only=True)
    jobTitle = serializers.CharField(source="job.title", read_only=True)
    candidateId = serializers.UUIDField(source="candidate_id", read_only=True)
    resumeId = serializers.UUIDField(source="resume_file_id", read_only=True, allow_null=True)
    resumeFilename = serializers.SerializerMethodField()
    status_history = ApplicationStatusHistorySerializer(many=True, read_only=True)
    match_result = serializers.SerializerMethodField()
    allowed_transitions = serializers.SerializerMethodField()
    interviews = serializers.SerializerMethodField()

    class Meta:
        model = Application
        fields = [
            "id",
            "jobId",
            "jobTitle",
            "candidateId",
            "resumeId",
            "resumeFilename",
            "name",
            "email",
            "phone",
            "resume",
            "parsed",
            "parse_status",
            "status",
            "allowed_transitions",
            "source",
            "status_history",
            "match_result",
            "interviews",
            "created_at",
        ]
        read_only_fields = fields

    def get_resumeFilename(self, obj):
        return obj.resume_file.original_filename if obj.resume_file else None

    def get_match_result(self, obj):
        latest = next(iter(obj.match_results.all()), None)
        if not latest:
            return None
        return MatchResultSerializer(latest).data

    def get_allowed_transitions(self, obj):
        request = self.context.get("request")
        role = getattr(getattr(request, "user", None), "role", "")
        return get_allowed_next_statuses(obj.status, role)

    def get_interviews(self, obj):
        return InterviewSerializer(obj.interviews.all(), many=True, context=self.context).data


class CandidateProfileSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)
    skills = serializers.SerializerMethodField()

    class Meta:
        model = CandidateProfile
        fields = [
            "id",
            "email",
            "full_name",
            "phone",
            "normalized_phone",
            "location",
            "skills",
            "source",
            "marketing_opt_in",
            "updated_at",
        ]
        read_only_fields = ["id", "email", "normalized_phone", "skills", "source", "updated_at"]

    def get_skills(self, obj):
        return [cs.skill.normalized_name for cs in obj.candidate_skills.select_related("skill").all()]


class CandidateProfileUpdateSerializer(serializers.Serializer):
    full_name = serializers.CharField(max_length=150, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    location = serializers.CharField(max_length=150, required=False, allow_blank=True)
    skills = serializers.JSONField(required=False)
    marketing_opt_in = serializers.BooleanField(required=False)


class DuplicateCandidateSerializer(serializers.ModelSerializer):
    candidate_a = CandidateProfileSerializer(read_only=True)
    candidate_b = CandidateProfileSerializer(read_only=True)
    reviewed_by_email = serializers.SerializerMethodField()

    class Meta:
        model = DuplicateCandidate
        fields = [
            "id",
            "candidate_a",
            "candidate_b",
            "similarity",
            "matched_fields",
            "reason",
            "review_status",
            "reviewed_by_email",
            "reviewed_at",
            "created_at",
        ]
        read_only_fields = fields

    def get_reviewed_by_email(self, obj):
        return obj.reviewed_by.email if obj.reviewed_by else None


class DuplicateReviewSerializer(serializers.Serializer):
    review_status = serializers.ChoiceField(
        choices=[
            DuplicateCandidate.ReviewStatus.CONFIRMED_DUPLICATE,
            DuplicateCandidate.ReviewStatus.NOT_DUPLICATE,
            DuplicateCandidate.ReviewStatus.DISMISSED,
        ]
    )


class ParsedResumeUpdateSerializer(serializers.Serializer):
    skills = serializers.ListField(child=serializers.CharField(), max_length=60, required=False, default=list)
    education = serializers.ListField(child=serializers.CharField(), max_length=30, required=False, default=list)
    experience = serializers.ListField(child=serializers.CharField(), max_length=40, required=False, default=list)
    summary = serializers.CharField(max_length=800, required=False, allow_blank=True, default="")


class AIOutputCreateSerializer(serializers.Serializer):
    output_type = serializers.ChoiceField(choices=AIOutput.OutputType.choices)
    applicationId = serializers.UUIDField(required=False, allow_null=True, default=None)
    jobId = serializers.UUIDField(required=False, allow_null=True, default=None)


class AIOutputEditSerializer(serializers.Serializer):
    content_json = serializers.DictField()


class AIOutputSerializer(serializers.ModelSerializer):
    applicationId = serializers.UUIDField(source="application_id", read_only=True, allow_null=True)
    jobId = serializers.UUIDField(source="job_id", read_only=True, allow_null=True)
    jobTitle = serializers.SerializerMethodField()
    candidateName = serializers.SerializerMethodField()
    created_by_email = serializers.SerializerMethodField()
    approved_by_email = serializers.SerializerMethodField()

    class Meta:
        model = AIOutput
        fields = [
            "id",
            "output_type",
            "applicationId",
            "jobId",
            "jobTitle",
            "candidateName",
            "content_json",
            "status",
            "created_by_email",
            "approved_by_email",
            "approved_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_jobTitle(self, obj):
        return obj.job.title if obj.job else None

    def get_candidateName(self, obj):
        return obj.application.name if obj.application else None

    def get_created_by_email(self, obj):
        return obj.created_by.email if obj.created_by else None

    def get_approved_by_email(self, obj):
        return obj.approved_by.email if obj.approved_by else None


class EmailQueueSerializer(serializers.ModelSerializer):
    aiOutputId = serializers.UUIDField(source="ai_output_id", read_only=True, allow_null=True)
    outputType = serializers.SerializerMethodField()

    class Meta:
        model = EmailQueue
        fields = [
            "id",
            "aiOutputId",
            "outputType",
            "recipient_email",
            "subject",
            "body",
            "status",
            "attempts",
            "error_message",
            "sent_at",
            "created_at",
        ]
        read_only_fields = fields

    def get_outputType(self, obj):
        return obj.ai_output.output_type if obj.ai_output else None


class WebhookDeliverySerializer(serializers.ModelSerializer):
    class Meta:
        model = WebhookDelivery
        fields = [
            "id",
            "target_url",
            "event_type",
            "status",
            "attempts",
            "max_attempts",
            "last_http_status",
            "error_message",
            "next_retry_at",
            "delivered_at",
            "created_at",
        ]
        read_only_fields = fields


class AutomationLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AutomationLog
        fields = [
            "id",
            "task_name",
            "status",
            "duration_ms",
            "summary",
            "details_json",
            "related_object_type",
            "related_object_id",
            "error_message",
            "created_at",
        ]
        read_only_fields = fields


class SegmentCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=150)
    skills = serializers.JSONField(required=False, default=list)
    location = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")


class SegmentSerializer(serializers.ModelSerializer):
    opted_in_count = serializers.SerializerMethodField()
    excluded_opt_out_count = serializers.SerializerMethodField()

    class Meta:
        model = Segment
        fields = [
            "id",
            "name",
            "skills_json",
            "location",
            "opted_in_count",
            "excluded_opt_out_count",
            "created_at",
        ]
        read_only_fields = fields

    def _audience(self, obj):
        if not hasattr(obj, "_cached_audience"):
            from .services_campaigns import get_segment_audience
            obj._cached_audience = get_segment_audience(obj)
        return obj._cached_audience

    def get_opted_in_count(self, obj):
        return len(self._audience(obj)[0])

    def get_excluded_opt_out_count(self, obj):
        return self._audience(obj)[1]


class CampaignCreateSerializer(serializers.Serializer):
    segmentId = serializers.UUIDField()
    jobId = serializers.UUIDField(required=False, allow_null=True, default=None)
    name = serializers.CharField(max_length=150)
    subject = serializers.CharField(max_length=255)
    body = serializers.CharField()


class CampaignEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampaignEvent
        fields = ["id", "event_type", "recipient_email", "detail", "created_at"]
        read_only_fields = fields


class CampaignSerializer(serializers.ModelSerializer):
    segmentId = serializers.UUIDField(source="segment_id", read_only=True)
    segmentName = serializers.CharField(source="segment.name", read_only=True)
    jobId = serializers.UUIDField(source="job_id", read_only=True, allow_null=True)
    approved_by_email = serializers.SerializerMethodField()
    events = CampaignEventSerializer(many=True, read_only=True)

    class Meta:
        model = Campaign
        fields = [
            "id",
            "segmentId",
            "segmentName",
            "jobId",
            "name",
            "subject",
            "body",
            "status",
            "approved_by_email",
            "approved_at",
            "sent_at",
            "events",
            "created_at",
        ]
        read_only_fields = fields

    def get_approved_by_email(self, obj):
        return obj.approved_by.email if obj.approved_by else None
