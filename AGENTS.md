# AGENTS.md — HireFlow Coding Guidelines

Read this file before modifying the repository.

## Project Stack

- **Frontend** (`hireflow-frontend/`): React 18, Vite 5, Bootstrap 5.3, `react-router-dom` 6, `pdfjs-dist`, `mammoth`
- **Backend** (`backend/`): Django 5.2 + Django REST Framework (DRF) 3.16
- **Database**: Neon PostgreSQL (replaces MySQL mentioned in the spec) via `DATABASE_URL` and `psycopg[binary]`. Keep `DISABLE_SERVER_SIDE_CURSORS = True` for the Neon pooler.
- **Background jobs**: Celery + Redis (planned; LLM calls currently run synchronously in the request path)
- **LLM**: Local Ollama running `qwen3:8b` via the OpenAI-compatible endpoint (`http://localhost:11434/v1/chat/completions`), isolated in `backend/core/llm.py`.

> Note: `docs/spec.md` was not present in the repository when this file was created. If it is added later, treat Neon PostgreSQL as replacing MySQL in the spec.

## Environment & OS Rules

- The development machine runs **Windows with 16 GB RAM**.
- Always provide **Windows PowerShell / Command Prompt** commands (e.g., `.venv\Scripts\activate`, `copy .env.example .env`, `$env:VAR="value"`). Do not assume bash-only syntax or POSIX tools.
- Keep resource usage mindful of 16 GB RAM (e.g., `qwen3:8b` local model; avoid running unnecessary heavy containers/services simultaneously).

## Secrets & Security

- Secrets live **only** in `backend/.env`.
- **Never** print, log, echo, hard-code, read into output, or commit secrets or `backend/.env`.
- Use `backend/.env.example` as a template with placeholder values only.
- Uploaded resumes and JD text are **untrusted data**: keep prompt-injection safeguards in `backend/core/llm.py` and avoid logging full applicant PII or resume contents.
- Never commit `.env`, `.venv/`, `node_modules/`, uploaded files, or local SQLite test databases.

## AI / Human-in-the-Loop Policy

- **AI suggests, the recruiter decides.**
- AI output is strictly advisory (e.g., summaries, extracted skills, match evidence).
- AI must **never** reject an applicant, advance a stage, change application status, or send messages/emails automatically.

## Architecture & Coding Rules

- **Backend enforces permissions**: authentication, authorization, validation, and duplicate/integrity checks belong in Django/DRF — never rely on frontend checks alone.
- **Service layer**: put business logic (parsing orchestration, matching, status transitions, duplicate checks, etc.) in dedicated service files (e.g., `backend/core/services.py` or `backend/core/services/`), **not** in views. Keep views thin (parse input, check permissions, call service, serialize response).
- **Single LLM boundary**: keep all model calls inside `backend/core/llm.py` (or a dedicated LLM module) with Pydantic schema validation and graceful fallback when the model fails.
- **Extend existing code**: modify and build on the existing `backend/` and `hireflow-frontend/` structure rather than rewriting or duplicating it.
- **Scope**: build **only** the requested module. Do not add unrequested features, refactors, or dependencies.

## Testing & Verification

- Every change/module must include automated tests.
- Tests **must** run with:
  - `LLM_MODE=mock` (no live Ollama or external API calls)
  - A **local SQLite database** (never connect tests to the Neon PostgreSQL database)
- At the end of every task, list the exact Windows commands needed to verify the change.

## Standard Windows Commands

### Backend setup & dev server

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
# Edit backend\.env locally with your Neon DATABASE_URL and DJANGO_SECRET_KEY
python manage.py makemigrations core
python manage.py migrate
python manage.py runserver
```

### Backend checks & tests (SQLite + mock LLM)

```powershell
cd backend
.venv\Scripts\activate
$env:LLM_MODE = "mock"
$env:DATABASE_URL = "sqlite:///:memory:"
$env:DJANGO_SECRET_KEY = "test-only-key"
python manage.py check
python manage.py test
```

### Frontend setup & dev server

```powershell
cd hireflow-frontend
npm install
npm run dev
```

### Frontend production build check

```powershell
cd hireflow-frontend
npm run build
```

## Current Repository Layout

- `backend/config/` — Django project settings (`settings.py`) and URL routing (`urls.py`)
- `backend/core/` — Core app (`models.py`, `views.py`, `llm.py`, `migrations/`)
- `backend/.env.example` — Environment variable template
- `backend/requirements.txt` — Python dependencies
- `hireflow-frontend/src/` — React app (`main.jsx`, `store.jsx`, `Pages.jsx`, `HR.jsx`, `matching.js`, `extract.js`, `styles.css`)
- `hireflow-frontend/vite.config.js` — Vite config with `/api` proxy to `http://localhost:8000`
