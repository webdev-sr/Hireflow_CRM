"""Protected resume file validation, storage, and server-side text extraction."""
import io
import os
from pathlib import Path
import uuid
import zipfile
from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import PermissionDenied, ValidationError

from .models import Application, CandidateProfile, Resume, User

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

ALLOWED_TYPES = {
    ".pdf": PDF_MIME,
    ".docx": DOCX_MIME,
}


def _validate_pdf(raw: bytes) -> str:
    if not raw.startswith(b"%PDF-"):
        raise ValidationError({"file": ["File content does not match a valid PDF signature."]})
    try:
        import fitz  # PyMuPDF

        with fitz.open(stream=raw, filetype="pdf") as doc:
            pages = [page.get_text("text") for page in doc]
        return "\n".join(p.strip() for p in pages if p and p.strip()).strip()
    except Exception as exc:
        raise ValidationError({"file": ["Could not read PDF file. Ensure it is not corrupted or encrypted."]}) from exc


def _validate_docx(raw: bytes) -> str:
    if not raw.startswith(b"PK\x03\x04"):
        raise ValidationError({"file": ["File content does not match a valid DOCX signature."]})
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise ValidationError({"file": ["File is not a valid DOCX document."]})
    except zipfile.BadZipFile as exc:
        raise ValidationError({"file": ["File content is not a valid DOCX archive."]}) from exc

    try:
        from docx import Document

        doc = Document(io.BytesIO(raw))
        chunks = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_text = " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                if row_text:
                    chunks.append(row_text)
        return "\n".join(chunks).strip()
    except Exception as exc:
        raise ValidationError({"file": ["Could not read DOCX file."]}) from exc


def validate_and_extract_resume(uploaded_file) -> tuple[str, str, str, bytes, str]:
    """Validate extension, size, MIME type, magic bytes, and extract text.

    Returns (safe_original_name, ext, content_type, raw_bytes, extracted_text).
    """
    max_bytes = getattr(settings, "MAX_RESUME_UPLOAD_BYTES", 5 * 1024 * 1024)
    if not uploaded_file:
        raise ValidationError({"file": ["No file uploaded."]})

    original_name = os.path.basename(uploaded_file.name or "resume")
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_TYPES:
        raise ValidationError({"file": ["Only PDF and DOCX files are allowed."]})

    content_type = (getattr(uploaded_file, "content_type", "") or "").split(";")[0].strip().lower()
    expected_mime = ALLOWED_TYPES[ext]
    if content_type != expected_mime:
        raise ValidationError({"file": [f"Invalid MIME type '{content_type}'. Expected '{expected_mime}'."]})

    if uploaded_file.size <= 0:
        raise ValidationError({"file": ["Uploaded file is empty."]})
    if uploaded_file.size > max_bytes:
        raise ValidationError({"file": ["Resume file exceeds the 5 MB size limit."]})

    raw = uploaded_file.read()
    if len(raw) <= 0:
        raise ValidationError({"file": ["Uploaded file is empty."]})
    if len(raw) > max_bytes:
        raise ValidationError({"file": ["Resume file exceeds the 5 MB size limit."]})

    extracted_text = _validate_pdf(raw) if ext == ".pdf" else _validate_docx(raw)
    return original_name[:255], ext, expected_mime, raw, extracted_text


def _protected_root() -> Path:
    root = Path(settings.PROTECTED_MEDIA_ROOT).resolve()
    (root / "resumes").mkdir(parents=True, exist_ok=True)
    return root


def save_protected_resume_file(ext: str, raw: bytes) -> str:
    """Save file outside public static paths using a UUID filename."""
    root = _protected_root()
    relative_path = Path("resumes") / f"{uuid.uuid4().hex}{ext}"
    full_path = (root / relative_path).resolve()
    if not str(full_path).startswith(str(root)):
        raise ValidationError({"file": ["Invalid storage path."]})
    full_path.write_bytes(raw)
    return relative_path.as_posix()


def upload_resume(user: User, uploaded_file) -> Resume:
    if user.role != User.Role.CANDIDATE:
        raise PermissionDenied("Only candidates can upload resumes.")
    profile, _ = CandidateProfile.objects.get_or_create(user=user)
    original_name, ext, content_type, raw, extracted_text = validate_and_extract_resume(uploaded_file)
    relative_path = save_protected_resume_file(ext, raw)
    return Resume.objects.create(
        candidate=profile,
        original_filename=original_name,
        content_type=content_type,
        file_size=len(raw),
        file_path=relative_path,
        extracted_text=extracted_text,
        parse_status=Resume.ParseStatus.PENDING,
    )


def list_resumes_for_user(user: User):
    if user.role != User.Role.CANDIDATE:
        raise PermissionDenied("Only candidates can list their own resumes.")
    profile, _ = CandidateProfile.objects.get_or_create(user=user)
    return Resume.objects.filter(candidate=profile)


def get_resume_file_for_download(user: User, resume_id) -> tuple[Resume, Path]:
    resume = get_object_or_404(Resume.objects.select_related("candidate", "candidate__user"), pk=resume_id)
    allowed = False
    if user.role == User.Role.ADMIN:
        allowed = True
    elif user.role == User.Role.CANDIDATE and resume.candidate.user_id == user.id:
        allowed = True
    elif user.role == User.Role.RECRUITER:
        allowed = Application.objects.filter(
            resume_file=resume, job__recruiter_id=user.id
        ).exists()
    if not allowed:
        raise PermissionDenied("You do not have permission to download this resume.")

    root = _protected_root()
    full_path = (root / resume.file_path).resolve()
    if not str(full_path).startswith(str(root)) or not full_path.exists():
        raise ValidationError({"detail": "Stored resume file is unavailable."})
    return resume, full_path
