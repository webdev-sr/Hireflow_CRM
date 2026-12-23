# HireFlow

AI-assisted recruitment CRM and workflow automation platform built with **React 18 + Vite + Bootstrap**, **Django 5.2 + DRF**, **Neon PostgreSQL**, **Celery + Redis**, and local **Ollama (`qwen3:8b`)**.

**Core principle:** *AI suggests, the recruiter decides.* AI outputs are strictly advisory and never reject, advance, or email applicants without explicit human approval.

---

## Requirements (Windows)

- Windows with 16 GB RAM recommended
- Python 3.10+ (tested on Python 3.13)
- Node.js 18+
- Portable Windows Redis 5 (`redis-server.exe --port 6380`) — Docker, WSL, and Memurai are not required
- Optional for live AI parsing/drafts: Ollama with `qwen3:8b` (`ollama pull qwen3:8b`)
- Neon PostgreSQL database (connection string stored **only** in `backend\.env`)

---

## First-Time Setup (Windows PowerShell)

### 1. Backend

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Edit `backend\.env` locally (never commit or paste secrets):
- `DATABASE_URL` — your Neon pooled PostgreSQL URL
- `DJANGO_SECRET_KEY` — random 32+ character string (`python -c "import secrets; print(secrets.token_urlsafe(48))"`)
- `CAREER_WEBHOOK_SECRET` — HMAC secret for incoming career-page webhooks
- `CRM_WEBHOOK_URL` — e.g. `http://localhost:8000/api/webhooks/mock-crm/`
- `CRM_WEBHOOK_SECRET` — HMAC secret for outgoing CRM webhooks
- `CELERY_BROKER_URL` — `redis://localhost:6380/0`
- `LLM_MODE` — `mock` (offline/deterministic) or `ollama` (live local model)
- `LLM_URL` — `http://localhost:11434/v1/chat/completions`
- `LLM_MODEL` — `qwen3:8b`

Apply migrations, optionally create an admin user, and seed fake demo data:

```powershell
cd backend
.venv\Scripts\activate
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_demo
```

`seed_demo` is idempotent and creates **fake `@hireflow.demo` accounts only** (default password `DemoPass!2026`, override with `$env:DEMO_SEED_PASSWORD`).

### 2. Frontend

```powershell
cd hireflow-frontend
npm install
```

---

## Running Locally (5 Windows PowerShell Terminals)

```powershell
# Terminal 1: Portable Redis 5 on port 6380
cd C:\path\to\redis-5
.\redis-server.exe --port 6380

# Terminal 2: Celery worker (Windows requires --pool=solo)
cd backend
.venv\Scripts\activate
celery -A config worker --loglevel=info --pool=solo

# Terminal 3: Celery Beat scheduler (separate process on Windows)
cd backend
.venv\Scripts\activate
celery -A config beat --loglevel=info

# Terminal 4: Django API
cd backend
.venv\Scripts\activate
python manage.py runserver

# Terminal 5: React dev server
cd hireflow-frontend
npm run dev
```

Useful URLs:
- App: `http://localhost:5173`
- Swagger UI: `http://localhost:8000/api/docs/`
- OpenAPI schema: `http://localhost:8000/api/schema/`

---

## Testing & Verification (SQLite + Mock LLM Only)

Tests never connect to Neon PostgreSQL or live Ollama:

```powershell
cd backend
.venv\Scripts\activate
$env:LLM_MODE = "mock"
$env:DATABASE_URL = "sqlite:///:memory:"
$env:DJANGO_SECRET_KEY = "test-only-key-that-is-at-least-32-bytes-long"
python manage.py check
python manage.py test core --verbosity=2
```

Frontend production build check:

```powershell
cd hireflow-frontend
npm run build
```

---

## 5-Minute Demo Script

1. **Candidate flow (`ananya@hireflow.demo` / `DemoPass!2026`)** — 1 min
   - Open `/jobs` to show only `PUBLISHED`, non-expired jobs.
   - Open `/profile` to show normalized `+91` phone, canonical skills, and the marketing opt-in/opt-out checkbox.
   - Open `/apply` to upload a PDF/DOCX resume (server validates size, MIME, magic bytes, extracts text) and submit (Celery queues parsing asynchronously; status starts `PENDING`).
   - Open `/my-applications` to show status history, scheduled interviews (private feedback hidden), and the `Withdraw application` button.

2. **Recruiter flow (`recruiter1@hireflow.demo` / `DemoPass!2026`)** — 2 min
   - Open `/hr` to show backend explainable matching (weighted score, `Recommended >= 60%`, skill-by-skill source & evidence, ignored negation such as `"No Django experience"`), AI parse status, manual correction editor, and protected resume download.
   - Open `/pipeline` to move a candidate through allowed stages, schedule an interview round, and add private interviewer feedback.
   - Open `/approvals` to generate a `DRAFT` email, edit it, and approve it (watch the approved email print in the Celery worker terminal via the console email backend).
   - Open `/campaigns` to show `Chennai Python Talent` excluding opted-out candidate `meera@hireflow.demo`.

3. **Admin flow (`admin@hireflow.demo` / `DemoPass!2026`)** — 2 min
   - Open `/admin/duplicates` to show flagged `Vikram Kumar` / `Kumar Vikram` pair (never auto-deleted or auto-merged).
   - Open `/admin/recruiters` to show create/deactivate recruiter access.
   - Open `/dashboard` to show funnel, time-to-hire (from immutable status history), applications per job (including 0-application draft), source analytics, automation monitor (tasks, email queue, webhook retries), and formula-safe **Export CSV**.
   - Open `http://localhost:8000/api/docs/` to show the live OpenAPI / Swagger UI.

---

## Spec Features Still Missing / Deferred

Based on `docs/spec.md`:
- **Real SMTP / transactional email provider** (uses Django's `console.EmailBackend` in development).
- **OCR for scanned/image-only PDFs** (PyMuPDF extracts embedded text only; manual text fallback is supported).
- **Semantic matching with embeddings** (matching is deterministic weighted keyword/alias/negation scoring; `EMBED_MODEL` is not wired yet).
- **Slack notifications** (status-change notifications log to `automation_logs` and deliver HMAC webhooks to CRM/mock CRM).
- **Production deployment hardening** (`DEBUG = True`, `ALLOWED_HOSTS = ["localhost", "127.0.0.1"]`, HTTPS/TLS, object storage for resumes, Redis-backed shared cache for multi-worker throttling, and frontend automated tests/CI).
