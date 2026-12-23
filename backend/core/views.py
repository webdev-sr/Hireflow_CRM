from django.conf import settings
from django.http import FileResponse, HttpResponse
from rest_framework import status as http_status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .models import AutomationLog, WebhookDelivery
from .permissions import IsAdmin, IsAdminOrRecruiter, IsCandidate
from .resume_upload import get_resume_file_for_download, list_resumes_for_user, upload_resume
from .serializers import (
    AIOutputCreateSerializer,
    AIOutputEditSerializer,
    AIOutputSerializer,
    ApplicationCreateSerializer,
    ApplicationSerializer,
    AutomationLogSerializer,
    CampaignCreateSerializer,
    CampaignSerializer,
    CandidateProfileSerializer,
    CandidateProfileUpdateSerializer,
    CreateRecruiterSerializer,
    DuplicateCandidateSerializer,
    DuplicateReviewSerializer,
    EmailQueueSerializer,
    EmailTokenObtainPairSerializer,
    InterviewCreateSerializer,
    InterviewFeedbackCreateSerializer,
    InterviewFeedbackSerializer,
    InterviewSerializer,
    InterviewUpdateSerializer,
    JobSerializer,
    JobUpdateSerializer,
    JobWriteSerializer,
    ParsedResumeUpdateSerializer,
    RecruiterStatusSerializer,
    RegisterSerializer,
    ResumeSerializer,
    SegmentCreateSerializer,
    SegmentSerializer,
    UserSerializer,
    WebhookDeliverySerializer,
)
from .services import (
    DuplicateResourceError,
    create_job,
    create_recruiter,
    get_application_for_user,
    list_applications_for_user,
    list_jobs_for_user,
    list_recruiters,
    register_candidate,
    rematch_application,
    reparse_application,
    set_recruiter_active,
    submit_application,
    update_application_parsed,
    update_application_status,
    update_job,
)
from .services_campaigns import (
    approve_campaign,
    create_campaign,
    create_segment,
    list_campaigns_for_user,
    list_segments_for_user,
    reject_campaign,
    send_campaign,
)
from .services_dashboard import export_applications_csv, get_dashboard_summary
from .services_drafts import (
    approve_ai_output,
    create_ai_draft,
    edit_ai_output,
    list_ai_outputs_for_user,
    list_email_queue_for_user,
    reject_ai_output,
)
from .services_pipeline import (
    list_interviews_for_user,
    schedule_interview,
    submit_interview_feedback,
    update_interview,
)
from .services_intake import (
    InvalidWebhookSignatureError,
    WebhookConfigError,
    get_candidate_profile,
    import_candidates_csv,
    list_duplicate_candidates,
    process_career_webhook,
    review_duplicate_candidate,
    update_candidate_profile,
)


class _LoginThrottle(SimpleRateThrottle):
    scope = "login"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class _ApplyThrottle(SimpleRateThrottle):
    scope = "apply"

    def get_cache_key(self, request, view):
        if request.method != "POST":
            return None
        ident = str(request.user.pk) if request.user and request.user.is_authenticated else self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class _WebhookThrottle(SimpleRateThrottle):
    scope = "webhook"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class LoginView(TokenObtainPairView):
    permission_classes = [AllowAny]
    serializer_class = EmailTokenObtainPairSerializer
    throttle_classes = [_LoginThrottle]


class RefreshView(TokenRefreshView):
    permission_classes = [AllowAny]


@api_view(["POST"])
@permission_classes([AllowAny])
def register(request):
    serializer = RegisterSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        user = register_candidate(**serializer.validated_data)
    except DuplicateResourceError as exc:
        return Response({"detail": str(exc)}, status=http_status.HTTP_409_CONFLICT)
    refresh = RefreshToken.for_user(user)
    return Response(
        {
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "user": UserSerializer(user).data,
        },
        status=http_status.HTTP_201_CREATED,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response(UserSerializer(request.user).data)


@api_view(["GET", "POST"])
@permission_classes([IsAdmin])
def recruiters(request):
    if request.method == "GET":
        return Response(UserSerializer(list_recruiters(), many=True).data)
    serializer = CreateRecruiterSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        recruiter = create_recruiter(**serializer.validated_data)
    except DuplicateResourceError as exc:
        return Response({"detail": str(exc)}, status=http_status.HTTP_409_CONFLICT)
    return Response(UserSerializer(recruiter).data, status=http_status.HTTP_201_CREATED)


@api_view(["PATCH"])
@permission_classes([IsAdmin])
def recruiter_detail(request, pk):
    serializer = RecruiterStatusSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    recruiter = set_recruiter_active(pk, serializer.validated_data["is_active"])
    return Response(UserSerializer(recruiter).data)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def jobs(request):
    if request.method == "GET":
        return Response(JobSerializer(list_jobs_for_user(request.user), many=True).data)
    serializer = JobWriteSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    job = create_job(request.user, serializer.validated_data)
    return Response(JobSerializer(job).data, status=http_status.HTTP_201_CREATED)


@api_view(["PATCH"])
@permission_classes([IsAdminOrRecruiter])
def job_detail(request, pk):
    serializer = JobUpdateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    job = update_job(request.user, pk, serializer.validated_data)
    return Response(JobSerializer(job).data)


@api_view(["GET", "POST"])
@permission_classes([IsCandidate])
def resumes(request):
    if request.method == "GET":
        return Response(ResumeSerializer(list_resumes_for_user(request.user), many=True).data)
    resume = upload_resume(request.user, request.FILES.get("file"))
    return Response(ResumeSerializer(resume).data, status=http_status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def resume_download(request, pk):
    resume, full_path = get_resume_file_for_download(request.user, pk)
    return FileResponse(
        open(full_path, "rb"),
        content_type=resume.content_type,
        as_attachment=True,
        filename=resume.original_filename,
    )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
@throttle_classes([_ApplyThrottle])
def applications(request):
    ctx = {"request": request}
    if request.method == "GET":
        return Response(ApplicationSerializer(list_applications_for_user(request.user), many=True, context=ctx).data)
    serializer = ApplicationCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    try:
        app = submit_application(
            request.user,
            job=serializer.validated_data["job"],
            resume=serializer.validated_data["resume"],
            resume_id=serializer.validated_data["resumeId"],
            name=serializer.validated_data["name"],
            phone=serializer.validated_data["phone"],
        )
    except DuplicateResourceError as exc:
        return Response({"detail": str(exc)}, status=http_status.HTTP_409_CONFLICT)
    return Response(ApplicationSerializer(app, context=ctx).data, status=http_status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def application_detail(request, pk):
    app = get_application_for_user(request.user, pk)
    return Response(ApplicationSerializer(app, context={"request": request}).data)


@api_view(["PATCH"])
@permission_classes([IsAdminOrRecruiter])
def status(request, pk):
    app = update_application_status(
        request.user,
        pk,
        request.data.get("status"),
        note=request.data.get("note", ""),
    )
    return Response(ApplicationSerializer(app, context={"request": request}).data)


@api_view(["POST"])
@permission_classes([IsCandidate])
def application_withdraw(request, pk):
    app = update_application_status(
        request.user,
        pk,
        "WITHDRAWN",
        note=request.data.get("note", "Application withdrawn by candidate."),
    )
    return Response(ApplicationSerializer(app, context={"request": request}).data)


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def application_interviews(request, pk):
    ctx = {"request": request}
    if request.method == "GET":
        items = list_interviews_for_user(request.user, pk)
        return Response(InterviewSerializer(items, many=True, context=ctx).data)
    serializer = InterviewCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    interview = schedule_interview(request.user, pk, serializer.validated_data)
    return Response(InterviewSerializer(interview, context=ctx).data, status=http_status.HTTP_201_CREATED)


@api_view(["PATCH"])
@permission_classes([IsAdminOrRecruiter])
def interview_detail(request, pk):
    serializer = InterviewUpdateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    interview = update_interview(request.user, pk, serializer.validated_data)
    return Response(InterviewSerializer(interview, context={"request": request}).data)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def interview_feedback(request, pk):
    serializer = InterviewFeedbackCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    fb = submit_interview_feedback(request.user, pk, serializer.validated_data)
    return Response(InterviewFeedbackSerializer(fb).data, status=http_status.HTTP_201_CREATED)


@api_view(["PATCH"])
@permission_classes([IsAdminOrRecruiter])
def application_parsed(request, pk):
    serializer = ParsedResumeUpdateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    app = update_application_parsed(request.user, pk, serializer.validated_data)
    return Response(ApplicationSerializer(app, context={"request": request}).data)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def application_reparse(request, pk):
    app = reparse_application(request.user, pk)
    return Response(ApplicationSerializer(app, context={"request": request}).data, status=http_status.HTTP_202_ACCEPTED)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def application_rematch(request, pk):
    app = rematch_application(request.user, pk)
    return Response(ApplicationSerializer(app, context={"request": request}).data, status=http_status.HTTP_200_OK)


@api_view(["GET", "PATCH", "PUT"])
@permission_classes([IsCandidate])
def candidate_profile(request):
    if request.method == "GET":
        return Response(CandidateProfileSerializer(get_candidate_profile(request.user)).data)
    serializer = CandidateProfileUpdateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    profile = update_candidate_profile(request.user, serializer.validated_data)
    return Response(CandidateProfileSerializer(profile).data)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def intake_csv(request):
    upload = request.FILES.get("file")
    if not upload:
        return Response({"detail": "Upload a CSV file under the 'file' field."}, status=http_status.HTTP_400_BAD_REQUEST)
    if upload.size > 5 * 1024 * 1024:
        return Response({"detail": "CSV file must be 5 MB or smaller."}, status=http_status.HTTP_400_BAD_REQUEST)
    try:
        content = upload.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        return Response({"detail": "CSV file must be UTF-8 encoded."}, status=http_status.HTTP_400_BAD_REQUEST)
    report = import_candidates_csv(content)
    return Response(report, status=http_status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([_WebhookThrottle])
def career_webhook(request):
    raw_body = request.body
    signature = request.headers.get("X-Signature", "")
    idempotency_key = request.headers.get("X-Idempotency-Key", "")
    try:
        payload, code = process_career_webhook(
            raw_body=raw_body,
            signature_header=signature,
            idempotency_key=idempotency_key,
        )
    except WebhookConfigError as exc:
        return Response({"detail": str(exc)}, status=http_status.HTTP_503_SERVICE_UNAVAILABLE)
    except InvalidWebhookSignatureError as exc:
        return Response({"detail": str(exc)}, status=http_status.HTTP_401_UNAUTHORIZED)
    return Response(payload, status=code)


@api_view(["GET"])
@permission_classes([IsAdmin])
def duplicates(request):
    review_status = request.query_params.get("status")
    items = list_duplicate_candidates(review_status)
    return Response(DuplicateCandidateSerializer(items, many=True).data)


@api_view(["PATCH"])
@permission_classes([IsAdmin])
def duplicate_review(request, pk):
    serializer = DuplicateReviewSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    item = review_duplicate_candidate(request.user, pk, serializer.validated_data["review_status"])
    return Response(DuplicateCandidateSerializer(item).data)


@api_view(["GET", "POST"])
@permission_classes([IsAdminOrRecruiter])
def ai_outputs(request):
    if request.method == "GET":
        status_filter = request.query_params.get("status")
        items = list_ai_outputs_for_user(request.user, status_filter)
        return Response(AIOutputSerializer(items, many=True).data)
    serializer = AIOutputCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    item = create_ai_draft(
        request.user,
        output_type=serializer.validated_data["output_type"],
        application_id=serializer.validated_data["applicationId"],
        job_id=serializer.validated_data["jobId"],
    )
    return Response(AIOutputSerializer(item).data, status=http_status.HTTP_201_CREATED)


@api_view(["PATCH"])
@permission_classes([IsAdminOrRecruiter])
def ai_output_edit(request, pk):
    serializer = AIOutputEditSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    item = edit_ai_output(request.user, pk, serializer.validated_data["content_json"])
    return Response(AIOutputSerializer(item).data)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def ai_output_approve(request, pk):
    item = approve_ai_output(request.user, pk)
    return Response(AIOutputSerializer(item).data)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def ai_output_reject(request, pk):
    item = reject_ai_output(request.user, pk)
    return Response(AIOutputSerializer(item).data)


@api_view(["GET"])
@permission_classes([IsAdminOrRecruiter])
def email_queue(request):
    items = list_email_queue_for_user(request.user)
    return Response(EmailQueueSerializer(items, many=True).data)


@api_view(["GET"])
@permission_classes([IsAdmin])
def automation_logs(request):
    return Response(AutomationLogSerializer(AutomationLog.objects.all()[:200], many=True).data)


@api_view(["GET"])
@permission_classes([IsAdmin])
def webhook_deliveries(request):
    return Response(WebhookDeliverySerializer(WebhookDelivery.objects.all()[:200], many=True).data)


@api_view(["POST"])
@permission_classes([AllowAny])
def mock_crm_webhook(request):
    """Local mock CRM endpoint verifying HMAC-SHA256 signature."""
    from .services_intake import verify_hmac_signature

    secret = getattr(settings, "CRM_WEBHOOK_SECRET", "")
    if secret and not verify_hmac_signature(request.body, request.headers.get("X-Signature", ""), secret):
        return Response({"detail": "Invalid signature."}, status=http_status.HTTP_401_UNAUTHORIZED)
    return Response({"status": "received"}, status=http_status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([IsAdminOrRecruiter])
def dashboard_summary(request):
    return Response(get_dashboard_summary(request.user))


@api_view(["GET"])
@permission_classes([IsAdminOrRecruiter])
def dashboard_export_csv(request):
    csv_text = export_applications_csv(request.user)
    response = HttpResponse(csv_text, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="hireflow-applications-report.csv"'
    return response


@api_view(["GET", "POST"])
@permission_classes([IsAdminOrRecruiter])
def segments(request):
    if request.method == "GET":
        return Response(SegmentSerializer(list_segments_for_user(request.user), many=True).data)
    serializer = SegmentCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    seg = create_segment(request.user, **serializer.validated_data)
    return Response(SegmentSerializer(seg).data, status=http_status.HTTP_201_CREATED)


@api_view(["GET", "POST"])
@permission_classes([IsAdminOrRecruiter])
def campaigns(request):
    if request.method == "GET":
        return Response(CampaignSerializer(list_campaigns_for_user(request.user), many=True).data)
    serializer = CampaignCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    campaign = create_campaign(request.user, serializer.validated_data)
    return Response(CampaignSerializer(campaign).data, status=http_status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def campaign_approve(request, pk):
    campaign = approve_campaign(request.user, pk)
    return Response(CampaignSerializer(campaign).data)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def campaign_reject(request, pk):
    campaign = reject_campaign(request.user, pk)
    return Response(CampaignSerializer(campaign).data)


@api_view(["POST"])
@permission_classes([IsAdminOrRecruiter])
def campaign_send(request, pk):
    result = send_campaign(request.user, pk)
    return Response(result, status=http_status.HTTP_200_OK)
