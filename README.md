# SkillBridge AI

Evidence-based Recognition of Prior Learning (RPL) assessment and personalised skill-gap training platform.
Requirements source of truth: [`docs/SKILLBRIDGE_AI_REQUIREMENTS.md`](docs/SKILLBRIDGE_AI_REQUIREMENTS.md).

## Local Infrastructure (Docker)

The local Docker stack provides:
- **PostgreSQL 15 + pgvector** (`pgvector/pgvector:pg15`) on port `5433` (configurable via `POSTGRES_PORT`, avoiding conflicts with any local service on `5432`)
- **Redis 7** (`redis:7`) on port `6379`
- **MinIO** (`pgsty/minio:RELEASE.2026-08-04T00-00-00Z` + `pgsty/mc:RELEASE.2026-11-12T00-00-00Z`) on ports `9000` (S3 API) and `9001` (Console), auto-initializing the `skillbridge-evidence` bucket
- **FastAPI Backend** (`./backend`, Python 3.11) on port `8000` with hot reload (`--reload`)

### Setup & Run (Docker)

1. Copy `.env.example` to `.env` and fill in non-default credentials (do not commit `.env`):
   ```powershell
   Copy-Item .env.example .env
   ```
2. Build and start all services (if recreating DB volumes from scratch, run `docker compose down -v` first):
   ```powershell
   docker compose up -d --build
   ```
3. Check service status:
   ```powershell
   docker compose ps -a
   ```
4. View backend logs:
   ```powershell
   docker compose logs -f backend
   ```
5. Run the automated infrastructure verification script:
   ```powershell
   powershell -ExecutionPolicy Bypass -File infra\verify_docker.ps1
   ```
6. Stop services when done:
   ```powershell
   docker compose down
   ```

## Backend Core (Database, Migrations, Tests, Quality)

The backend uses **sync SQLAlchemy 2.x + `psycopg` (v3)** so FastAPI routes, Alembic migrations, and upcoming Celery workers share the same models and DB sessions without dual sync/async engine bridges.

### Run Migrations (inside Docker)

```powershell
docker compose exec backend alembic upgrade head
```

### Run Tests, Linter, and Type Checker (inside Docker)

```powershell
docker compose exec backend pytest
docker compose exec backend ruff check app tests alembic
docker compose exec backend mypy app
```

### Worker & Consent APIs (P5)

- `GET/PUT /api/v1/workers/me` — worker profile & weighted completion percentage (`0–100`)
- `GET/POST/PUT /api/v1/workers/me/experience` — draft/submitted experiences (`original_description` preserved untouched)
- `GET/POST /api/v1/workers/me/documents` — MinIO upload (`skillbridge-evidence` bucket) with size/extension/magic-number validation and random keys
- `GET/PUT /api/v1/workers/me/skills` — declared/confirmed/removed skills (`AI`/`MANUAL`)
- `GET/POST /api/v1/consents` — grant/revoke `DATA`, `MEDIA`, `GPS`, `AI`, `RESEARCH` consents
- `GET /api/v1/workers/me/export` & `DELETE /api/v1/workers/me` — JSON data export and soft deletion request

### Authentication & RBAC APIs (P3)

- `POST /api/v1/auth/register` — worker self-registration (always `WORKER`, Argon2id password hash, dispatches OTP via `NotificationProvider`)
- `POST /api/v1/auth/login` — Bearer JWT (`sub`, `role`, `jti`, `iat`, `exp`) + rotating refresh token, lockout after repeated failures, OTP verification gate, and TOTP MFA for `ADMIN`/`ASSESSOR`
- `POST /api/v1/auth/refresh` & `POST /api/v1/auth/logout` — rotating refresh tokens with family-wide reuse revocation
- `POST /api/v1/auth/otp/send` & `POST /api/v1/auth/otp/verify` — hashed 6-digit OTPs (dev OTP logged only when `ENVIRONMENT=development`)
- `POST /api/v1/auth/password/forgot` & `POST /api/v1/auth/password/reset` — non-enumerating password reset
- `POST /api/v1/auth/mfa/setup` & `POST /api/v1/auth/mfa/confirm` — `pyotp` TOTP MFA enrollment (`ADMIN`/`ASSESSOR`)
- `POST /api/v1/admin/users` — Admin-only creation of `ASSESSOR` / `ADMIN` accounts
- **Dev toggles (blocked in `production`):**
  - `SKIP_OTP_VERIFICATION=false` (can be set `true` in local `development` to bypass OTP check before login)
  - `REQUIRE_ADMIN_ASSESSOR_MFA=false` (must be `true` in `production`)

#### Seed Illustrative Dev Accounts (Refused when `ENVIRONMENT=production`)

```powershell
docker compose exec backend python -m scripts.seed_auth
```

Seeded `ILLUSTRATIVE` dev accounts (non-production only):
- **Admin:** `admin@skillbridge.local` / `9000000001` — password `AdminDevPassword!2026`
- **Assessor:** `assessor@skillbridge.local` / `9000000002` — password `AssessorDevPassword!2026`
- **Worker:** `lakshmi@skillbridge.local` / `9000000003` — password `WorkerDevPassword!2026`

## Frontend Shell (React + Vite + Tailwind + i18n) (P4)

The frontend lives in `frontend/` and runs on `http://localhost:5188` for Vite dev (`npm run dev`) and `http://localhost:4173` for Vite preview (`npm run preview`) so both ports remain outside the Windows TCP reserved port ranges (configured in `CORS_ORIGINS` without temporary `.env` edits).

### Run Frontend Locally

```powershell
cd frontend
npm install
npm run dev
```

Or run via Docker Compose (`docker compose up -d --build frontend`).

### Lint, Test, and Build

```powershell
cd frontend
npm run lint
npm run format:check
npm test
npm run build
```

### Playwright End-to-End Test (P7)

Prerequisites: the Docker stack (`postgres`, `redis`, `minio`, `backend`) must be running with migrations applied and seeded dev accounts:

```powershell
docker compose up -d
docker compose exec backend alembic upgrade head
docker compose exec backend python -m scripts.seed_auth
```

Then run the E2E suite (uses local Chrome on Windows via `playwright.config.ts` so no browser binaries are committed):

```powershell
cd frontend
npm run test:e2e
```

### Tamil Localization Review Notice (`NEEDS NATIVE REVIEW`)

All Tamil translations in [`frontend/src/i18n/locales/ta.json`](frontend/src/i18n/locales/ta.json) marked `NEEDS NATIVE REVIEW` should be reviewed by a native Tamil speaker before production release, especially:
- `worker.consents.subtitle` and `worker.consents.types.{DATA,MEDIA,GPS,AI,RESEARCH}.description`
- `worker.profile.exportDesc`, `worker.profile.deleteDesc`, `worker.profile.deleteConfirmBody`
- `worker.voice.consentRequired`
- `worker.skills.declaredBanner`

### Known Security Limitation (P4 Shell)

- **In-memory tokens only:** Both `accessToken` and `refreshToken` are stored **strictly in memory** (Zustand store, never in `localStorage` or `sessionStorage`). Consequently, **a full page reload clears the session and requires logging in again**. This is documented in [`docs/FRONTEND_SECURITY_NOTES.md`](docs/FRONTEND_SECURITY_NOTES.md) and will be revisited in the security-hardening phase (P9) using `HttpOnly` refresh cookies.
- **UX-only route guards:** React Router `RoleGuard` only controls client navigation; all authorization is enforced by the FastAPI backend.

### AI Skill Extraction & Speech APIs (P6)

- **Taxonomy seed (ILLUSTRATIVE):** [`data/skills_tailoring.json`](data/skills_tailoring.json) (English & Tamil synonyms + categories)
- `POST /api/v1/ai/extract-skills` — hybrid keyword + Sentence-BERT (`paraphrase-multilingual-MiniLM-L12-v2`) extractor with rule-based fallback; saves `ai_extraction_results` and proposes `worker_skills` with `status="DECLARED"` (never `VERIFIED`)
- `POST /api/v1/ai/transcribe` — uploads audio (WAV/MP3/OGG/WebM/M4A) to MinIO and queues `ai.transcribe_audio` on Celery (`celery-ai` container, `ai` queue) using `faster-whisper`
- `GET /api/v1/ai/tasks/{taskId}` — owner-checked async task status and transcript result
- **Model size & offline cache:** Set `WHISPER_MODEL_SIZE=tiny` (or `base`) in `.env`. Both Sentence-BERT and Whisper models are cached in the `ai_model_cache` Docker volume (`/app/.model_cache`); set `AI_OFFLINE_ONLY=true` once cached to prevent outbound downloads.

#### Run Skill Extraction Evaluation Script

```powershell
docker compose exec backend python -m scripts.eval_skill_extraction
```

### Qualification Matching Calibration & Evaluation (P9)

- Calibration constants (`MATCH_SIM_FLOOR=0.38`, `MATCH_SIM_CEILING=0.85`, `MATCH_NOS_MIN_STRENGTH=0.20`, `MATCH_BAND_STRONG_MIN=0.60`, `MATCH_BAND_PARTIAL_MIN=0.31`) are configurable in `backend/app/core/config.py` and tracked inside `qualification_matches.engine_version`.
- **Important:** These parameters were fitted on a small illustrative sample (`QP-ILLUSTRATIVE-001`) and must be re-checked and recalibrated when more qualifications or real criteria are imported.
- Run matching evaluation (uses `QP-ILLUSTRATIVE-001` plus an in-fixture distractor):

```powershell
docker compose exec backend python -m scripts.eval_qualification_matching
```

### Assessor Candidate Review & Document Access Notes (P11)

- **Identity documents excluded (`ID_DOC`):** Documents uploaded with `doc_type=ID_DOC` are intentionally excluded from assessor document listings and return `403` on the presigned document URL endpoint (`GET /api/v1/assessor/candidates/{assignment_id}/documents/{doc_id}/url`) pending implementation of the dedicated candidate identity verification workflow.
- **Presigned URLs & `MINIO_PUBLIC_ENDPOINT`:** Document links use short-lived (`DOCUMENT_URL_EXPIRY_SECONDS=180`) S3v4 presigned URLs signed against `MINIO_PUBLIC_ENDPOINT` (`http://localhost:9000` in local dev) with `ResponseContentType` and `ResponseContentDisposition` (`inline` for PDF/images, `attachment` otherwise). Signed URLs and `storage_key` values are never logged or written to `audit_logs`, and `validate_production_security` requires a public `https://` `MINIO_PUBLIC_ENDPOINT` when `ENVIRONMENT=production`.

### Practical Checklist, Scoring & Post-Submit Corrections (P12)

- **Start assessment window:** `POST /api/v1/assessments/{id}/start` checks server UTC time only against `[scheduled_at - ASSESSMENT_START_WINDOW_MINUTES_BEFORE, scheduled_at + ASSESSMENT_START_WINDOW_MINUTES_AFTER]` (defaults: 30 min before to 120 min after), requires active `MEDIA` consent and a confirmation record (`method`, short `note` without ID numbers), and locks the assignment row (`SELECT ... FOR UPDATE`).
- **Decimal precision:** Criterion scores, `max_score`, `required_level`, and rubric `score_value` are stored as PostgreSQL `NUMERIC(10, 2)` and validated using `Decimal` (up to `SCORE_DECIMAL_PLACES=2`).
- **`NOT_ASSESSED` gap-engine contract:** Optional criteria (non-mandatory, non-safety_critical) may be marked `NOT_ASSESSED` with a reason on submit. The downstream skill-gap engine MUST treat `NOT_ASSESSED` as `PENDING_VERIFICATION`, never as a competency pass or a gap.
- **Correction requests:** `POST /api/v1/assessments/{id}/corrections` records a `PENDING` correction request after `SUBMITTED_BY_ASSESSOR` while preserving `old_value`; `assessment_results` remain immutable. The approver review/decision workflow is deferred to a later phase.

### Resumable Evidence Upload Backend (P13)

- **Upload architecture & chunk limits:** Uses server-relayed chunked uploads (`POST /api/v1/evidence/uploads` -> `PUT /api/v1/evidence/uploads/{sid}/parts/{n}` -> `POST /api/v1/evidence/uploads/{sid}/complete`) staged under MinIO prefix `staging/{sid}/`, avoiding S3's 5 MiB non-final part restriction while keeping API containers stateless. Chunk size must be between `256 KB` and `8 MB` (`EVIDENCE_MIN_CHUNK_BYTES`..`EVIDENCE_MAX_CHUNK_BYTES`, max `2048` parts). Part endpoints validate `Content-Length` before reading the request stream and spool to disk without buffering full chunks in memory (any reverse proxy such as Nginx must allow at least `client_max_body_size 10m;`).
- **Integrity, MIME & consent enforcement:** On `/complete`, the session row is locked (`SELECT ... FOR UPDATE`), worker `MEDIA` consent is re-checked, staged parts are stream-assembled and verified against both client SHA-256 and magic-number signatures (extension is derived strictly from verified magic bytes, never filename/MIME), failures mark evidence `UPLOAD_FAILED`, cross-worker SHA-256 matches flag `duplicate_of` + `FRAUD_SIGNAL` silently for review without leaking identity, and replacements (`POST /api/v1/evidence/{id}/replace`) supersede the previous version atomically upon `/complete`.
- **Abandoned upload cleanup:** Docker Compose runs both `celery-media` (queue `media`) and `celery-beat` executing `media.cleanup_expired_upload_sessions` every 15 minutes (`EXPIRED` + `UPLOAD_FAILED` + MinIO staging cleanup), backed by a MinIO bucket lifecycle rule expiring `staging/` objects after `EVIDENCE_STAGING_LIFECYCLE_DAYS` (default 2 days).
- **Run resumable upload demo (auto-generates a sample clip via `ffmpeg` or accepts `--file`):**

```powershell
docker compose exec backend python -m scripts.upload_demo
```

### Media Processing Worker, ClamAV & SSE (P14)

- **Worker isolation & container limits:** `celery-media` builds from [Dockerfile.media](file:///e:/Projects/SkillBridge/backend/Dockerfile.media) under a non-root user (`skillbridge`) with `ffmpeg`/`ffprobe`, `fonts-dejavu-core`, `Pillow`, `pillow-heif`, and `opencv-python-headless`, low laptop-friendly concurrency (`CELERY_MEDIA_CONCURRENCY=1`), `cpus: 2.0`, and `mem_limit: 2g`. FFmpeg/ffprobe execute via argument lists (`shell=False`, `-nostdin`, `-protocol_whitelist file`), bounded temporary directories cleaned up on completion/failure, free-disk checks before processing large uploads, duration-scaled kill timeouts, and input/output resolution, FPS, and byte caps.
- **ClamAV (`clamd`) requirements:** Docker Compose pins `clamav/clamav:1.4.7-debian13-slim` with `StreamMaxLength=525M`, `MaxFileSize=525M`, `MaxScanSize=525M`, and a persistent `clamav_db` signature volume. `clamd` requires **2–4 GiB RAM** (`mem_limit: 3g`) and **outbound internet access** for initial `freshclam` signature downloads/updates. Any scanner error, size-limit error, or timeout maps to retryable `PROCESSING_FAILED` (never treated as clean); in development only, `CLAMAV_DEV_ALLOW_SKIP=true` permits skipping only when `clamd` is unreachable (refused when `ENVIRONMENT=production`). Infected files move atomically to `quarantine/` (retained `EVIDENCE_QUARANTINE_RETENTION_DAYS=30` days, never served via URLs), mark `UPLOAD_FAILED` (`MALWARE_DETECTED`), and notify active admins with evidence ID only.
- **Photos & playback:** HEIC/HEIF photos are supported via `pillow-heif`. Derivatives apply EXIF orientation before stripping all EXIF/GPS metadata and guard against decompression bombs (`MEDIA_MAX_PHOTO_PIXELS=25_000_000`). `GET /api/v1/evidence/{id}/stream-url` supports `variant=playback|original|thumbnail` (auditing every original download and forcing `attachment` disposition + fixed MIME types for `DOC` and `AUDIO`).
- **Reliability & SSE proxy buffering:** Celery tasks enforce soft/hard limits (`900s`/`1020s`) inside Redis `visibility_timeout=1800s`, fence writes with a per-attempt `processing_token`, and rely on a Celery Beat sweeper (`media.sweep_stuck_processing_evidence`, recovering both stuck `PROCESSING` > 20m and lost-enqueue `UPLOADED` > 3m). Real-time status streams use a 30s single-use ticket (`POST /api/v1/evidence/events/ticket` -> `GET /api/v1/evidence/events?ticket=...`) over `redis.asyncio` with no DB session held; **any reverse proxy (e.g. Nginx) must disable buffering (`proxy_buffering off;`)** for `/api/v1/evidence/events`.

### Evidence Capture Frontend & Offline Queue (P15)

- **Consent & privacy gates:** Capture and upload strictly check `media_consent_granted` and `gps_consent_granted` from `GET /api/v1/assessments/{assignment_id}/evidence-completeness` before every capture start and upload resume. Browser geolocation (`navigator.geolocation`) is never called unless `gps_consent_granted` is true.
- **Browser capture, streaming hash & Dexie queue:** Supports `getUserMedia` + `MediaRecorder` video/audio capture with live task/criterion/timer overlay, front/back camera switching, Low-bandwidth/Standard presets, screen wake lock, parameter-free canonical MIME normalization, photo canvas capture, and document picker. Files are sliced (`1 MB` chunks) inside a Web Worker (`hash-wasm`) so large videos up to 500 MB are never buffered wholly in memory. Blobs and resumable progress persist in IndexedDB (`Dexie`); **authentication tokens and credentials stay strictly in memory** (never written to IndexedDB or `localStorage`).
- **Offline encryption deferred (`OF-10`):** Local IndexedDB queue encryption at rest is scheduled for the upcoming dedicated offline-sync phase; shared-device users are prompted on logout with unfinished uploads and can clear their local queued items at any time.
- **Playwright fake-camera E2E test:** Requires the full Docker Compose stack running (`postgres`, `redis`, `minio`, `backend`, `clamd`, `celery-media`, `frontend`):

```powershell
cd frontend
npm run test:e2e
```

- **Testing live camera capture on a phone:** Browsers block `navigator.mediaDevices.getUserMedia` on plain `http://<LAN-IP>:5188` origins because only `localhost` and `https://` are Secure Contexts. **Do not bypass browser security flags or weaken backend HTTPS checks.** For mobile testing, expose the Vite dev server (and API over HTTPS) using an HTTPS dev tunnel such as `cloudflared tunnel --url http://localhost:5188` (with `VITE_API_BASE_URL` pointing to an HTTPS-tunneled backend URL and updated `CORS_ORIGINS`), or test directly over USB with Chrome Android port forwarding (`chrome://inspect/#devices` forwarding `localhost:5188` and `localhost:8000` so the phone loads `http://localhost:5188`).

### Evidence Verification, Timestamped Segments & Admin Management (P16)

- **Recording assessor = verifying assessor:** Only the active assigned assessor on the assignment can record verification decisions (`POST /api/v1/evidence/{id}/verify`) while the evidence is `PENDING_VERIFICATION` and the assignment is `IN_PROGRESS` or `SUBMITTED_BY_ASSESSOR`. Decisions made while `SUBMITTED_BY_ASSESSOR` are tagged as `decided_after_submission` in verification history and `audit_logs`. Admin users have read-only access to evidence, histories, and access logs (`403` on verify/segment/comment/replace); workers receive `403` across all evidence endpoints.
- **Idempotence & replacement rules:** Verification uses a row lock (`SELECT ... FOR UPDATE`) plus conditional compare-and-set. Repeating the exact same decision and normalized comment replays the stored result without inserting a duplicate history row; submitting a different decision or a different comment returns `409 Conflict`. `POST /api/v1/evidence/{id}/replace` is permitted only for `PENDING_VERIFICATION`, `REJECTED`, and `ADDITIONAL_EVIDENCE_REQUIRED`; `VERIFIED` items return `409` (requiring a dedicated correction flow).
- **Cross-criterion segments are informational only:** Timestamped segments (`POST /api/v1/evidence/{id}/segments`) can be created and soft-deleted only while `evidence.status == "PENDING_VERIFICATION"`, and become read-only once a verification decision is recorded. A segment tagged to a different `criterion_id` than `evidence.criterion_id` is **informational only** — only `evidence.criterion_id` counts toward criterion completeness (`GET /api/v1/assessments/{id}/evidence-completeness`), verified counts, checklist counts, and downstream skill-gap evaluation.
- **Usable vs verified counts & P18 gap contract:** `is_usable_evidence_status` counts `PENDING_VERIFICATION` and `VERIFIED` only (ignoring `REJECTED`, `ADDITIONAL_EVIDENCE_REQUIRED`, `UPLOAD_FAILED`, `PROCESSING_FAILED`, `SUPERSEDED`, `UPLOADING`, `UPLOADED`, `PROCESSING`), while verified completeness counts `VERIFIED` only. Both `GET /api/v1/assessments/{id}/checklist` and `POST /api/v1/assessments/{id}/submit` expose `progress.unverified_scored_criteria` to warn assessors before submitting while still allowing submission; P18's skill-gap engine will treat scored results lacking `VERIFIED` evidence as `PENDING_VERIFICATION`.
- **Admin evidence & retention settings:** `GET /api/v1/admin/evidence`, `GET /api/v1/admin/evidence/rejected-missing` (paginated and filterable by assignment status), and `GET`/`PUT /api/v1/admin/evidence/retention` provide oversight. Retention policy changes require an explicit `reason` logged to `audit_logs`. Retention durations are policy configuration only — **legal and statutory retention rules must be confirmed before any automated deletion job is added**; no automatic deletion runs in this phase.

### AI-Assisted Scoring Support (P17)

- **Privacy, locality & consent boundary:** Automated review checks (`LOW_SCORE`, `BORDERLINE`, `NOTE_SCORE_MISMATCH`, `UNUSUAL_PATTERN`) read **only data already visible to the assigned assessor** on the assignment, execute entirely in-process using deterministic rubric rules and local lexicon files (`data/lexicons/scoring_notes_en_ta.json`), use **no external ML model**, and make **zero network calls**. Automated checks require the candidate's active `AI` consent (`"automated review of assessment notes"`); plain validation workflow checks (`UNSCORED_CRITERION`, `MISSING_EVIDENCE`, `UNVERIFIED_EVIDENCE`) run without AI consent.
- **Disjoint evidence checks & non-mutation isolation:** Evidence flags reuse the P16 helpers (`is_usable_evidence_status`, `is_verified_evidence_status`) so `MISSING_EVIDENCE` and `UNVERIFIED_EVIDENCE` are strictly disjoint. During `POST /api/v1/assessments/{id}/analyze-scoring`, feature extraction runs inside an isolated read-only database transaction (`SET TRANSACTION READ ONLY` as the first statement on a separate session/connection), and the write transaction locks the assignment row and upserts only `scoring_flags` (keyed by `(assignment_id, criterion_id, flag_type)` with `NULLS NOT DISTINCT`) plus counts-only `audit_logs`. Analysis never modifies `assessment_results`, observations, evidence, or assignment status and never blocks scoring, submission, or verification.
- **Tamil lexicon notice:** The English and Tamil word lists in [scoring_notes_en_ta.json](file:///e:/Projects/SkillBridge/data/lexicons/scoring_notes_en_ta.json) are **ILLUSTRATIVE** only. **A fluent Tamil-speaking domain reviewer MUST validate all Tamil terms and negation patterns before relying on `NOTE_SCORE_MISMATCH` in production.** Run the 18-sample illustrative sanity check:

```powershell
docker compose exec backend python -m scripts.eval_note_mismatch
```

### Rule-Based Skill-Gap Detection Engine (P18)

- **Deterministic, no AI consent required:** Skill-gap detection in [engine.py](file:///e:/Projects/SkillBridge/backend/app/ai/gap_detection/engine.py) is **rule-based skill-gap analysis** against the pinned qualification version's official criteria and rubrics. It requires no AI consent, uses zero ML/network calls, and never reads P17 advisory `scoring_flags`.
- **Golden rules & X-24:** A criterion with zero `VERIFIED` evidence (or marked `NOT_ASSESSED`, or missing `required_level` / unmapped categorical `outcome_value`) evaluates strictly as `PENDING_VERIFICATION` (with rubric `data_quality_warning` surfaced to assessor and read-only admin). `CATEGORICAL` criteria map recorded `outcome` solely to the rubric level whose `outcome_value` equals it and compare `score_value` against `required_level` (no name heuristics). When `VERIFIED` evidence exists, `needs_more_evidence` is ignored and noted in the assessor explanation. Safety-critical and mandatory non-demonstrated items set `critical=true` and populate `critical_items` without any overall pass/competent decision or percentage.
- **Immutable runs, approval & known submission limits:** `POST /api/v1/skill-gaps/analyze/{assignment_id}` locks the assignment row (`SELECT ... FOR UPDATE`), accepts `SUBMITTED_BY_ASSESSOR` or `UNDER_REVIEW` only, and returns existing `DRAFT` runs if `input_fingerprint` is unchanged. Runs approved via `POST /api/v1/skill-gaps/runs/{run_id}/approve` (requiring `acknowledge_pending=true` + comment when `PENDING_VERIFICATION` criteria remain) enforce at most one `APPROVED` run per assignment via partial unique index and transition to `GAP_ANALYSIS_DONE` (after which further `analyze` returns `409`; changing an approved result requires a later correction/reassessment flow). Evidence `verify` is permitted in `UNDER_REVIEW` (marked `"decided after submission"`), while **uploads and replacements remain closed after submission** pending a future controlled reopen flow.
- **Worker privacy:** `GET /api/v1/workers/me/skill-gaps` returns `APPROVED` runs only using neutral status labels (`Shown`, `Partly shown`, `Not yet shown`, `Awaiting evidence or review`), a `"Required item"` tag, number-free reason wording mapped from `worker_reason_code`, and `"This is not a certificate and not a pass/fail decision."` — never raw scores, observations, rubric labels, evidence IDs, or warnings.

### Training Catalogue & Rule-Based Recommendations (P19)

- **Rule-based, catalogue-only recommendations:** `recommend_training` in [engine.py](file:///e:/Projects/SkillBridge/backend/app/ai/recommendation/engine.py) uses zero AI/ML models, zero network calls, and requires no AI consent. It reads **only** the assignment's latest `APPROVED` `skill_gap_run` (requiring `assignment.status == "GAP_ANALYSIS_DONE"`), recommends modules strictly for `GAP_IDENTIFIED` and `PARTIALLY_DEMONSTRATED` items (never `DEMONSTRATED` or `PENDING_VERIFICATION`), excludes inactive modules/providers, `0`-seat or past `next_start_date` offerings (evaluated in `Asia/Kolkata`), and `is_illustrative` catalogue entries when `ENVIRONMENT=production`. Circular prerequisites are detected without looping and surfaced as `data_quality_warnings`.
- **Stable-code mapping & immutable module revisions:** `competency_training_map` and `training_modules.prerequisite_module_codes` reference stable `module_code`, `qualification_code`, `nos_code`, and nullable `criterion_code` values (never DB row IDs), so importing/activating new qualification versions keeps mappings working while flagging missing codes in `GET /api/v1/admin/training/needs-attention`. Editing an unreferenced module updates in place; editing any module referenced by a `training_recommendations` row inserts `revision + 1` (`is_latest=true`) so past plans preserve exact historical module text.
- **Assessor review & strict worker view:** Assessors decide each item (`APPROVED` / `REJECTED` with required reason), can add eligible active alternatives (`POST /api/v1/training/plans/{id}/suggest-alternative`), and approve plans (requiring a comment if all recommendations were rejected). Plan approval never alters `assessment_assignments.status`. `GET /api/v1/workers/me/training-plan` exposes only `APPROVED` plans and `APPROVED` modules (hiding rejected items, assessor notes, contact emails, ranks, revisions, alternative flags, and scores) and computes `training_saved_hours` as an estimate only when `qualifications.full_programme_hours` is configured. Enrolment, progress tracking, and completion proof belong to a follow-up phase (`completed_module_codes` will feed prerequisite checks there).
- **Seed illustrative tailoring training data (non-production only):**

```powershell
docker compose exec backend python -m scripts.seed_training
```

### Training Enrolments, Self-Reported Progress & Completion Proof (P19b)

- **Strict separation from competency decisions:** Completing a training module **NEVER changes any competency status, skill-gap result, assessment score, or assessment approval**, and never automatically creates or schedules a reassessment. Confirming completion emits only a minimal in-app `"Training completed; consider reassessment"` notification to the assessor of the assignment owning the training plan (`plan.assignment_id`, falling back to active admins if that assessor is inactive) and updates `completed_module_codes` solely when generating **new** training plans (existing `APPROVED` plans never change).
- **Enrolment lifecycle & worker claims:** Workers can request enrolment (`POST /api/v1/workers/me/training/enrolments`) only for `APPROVED` recommendations in their own `APPROVED` plan (blocked for inactive modules, `0` seats, past start dates, active duplicate module enrolments, or incomplete catalogue prerequisites). Assigned assessors (under the exact P11 current-assignment / post-completion window rule; admin only once lapsed) or admins confirm/decline requests (with audited `override_prerequisite_reason` when overriding incomplete catalogue prerequisites). Worker progress slider values (`0–100%`) are explicitly self-reported claims (`Reported by you`) protected by optimistic locking and rate limiting; reaching `100%` never triggers completion. Claims require at least one non-rejected proof document OR `provider_reference_text`, and workers can withdraw (`WITHDRAWN`) from active statuses including `COMPLETION_CLAIMED`. Training provider login/confirmation is out of scope in P19b and reserved as a future option.
- **Proof storage, scanning & personal-data retention:** `POST /api/v1/workers/me/training/enrolments/{id}/proofs` fixes document type to `TRAINING_PROOF`, caps proofs at **5 per enrolment**, validates magic numbers and size (`20 MB`), and runs `MalwareScanner` (`ClamdScanner`) on a temporary file **before** storing anything in MinIO under a random UUID key (`storage_key` is never exposed). Infected uploads and unreachable/errored scans (failing closed in `ENVIRONMENT=production`) leave zero stored objects. Reviewers view proofs exclusively via short-lived signed URLs (`180s`, rate-limited, access-logged, and audit-logged without logging URLs). Completion proof files are **personal data** subject to admin retention governance; **no automated proof-deletion job is implemented in P19b**.
- **Admin reporting & CSV formula safety:** `GET /api/v1/admin/training/completion-report` (read-only, paginated) computes status counts, `confirmed_without_proof_count`, average and median completion hours strictly from `COMPLETED` enrolments having both confirmed dates (`enrolled_at` and `completed_at`), and surfaces `excluded_duration_count`. `GET /api/v1/admin/training/completion-report.csv` outputs `worker_id` only (no contact details, names, or free-text notes/reasons) and prefixes leading `=`, `+`, `-`, `@`, `\t`, `\r` in text cells with `'`.

### Assessor Consistency Analysis & Quality Research Layer (P20)

- **Strict non-mutation guarantee:** `reviewer_assignments`, `assessor_reviews`, `review_agreement_results`, and `disputes` form an isolated quality and research layer. Reviewer scores, agreement outputs, `THIRD_ADJUDICATOR` entries, and resolved disputes **NEVER modify official `assessment_results` or `assessment_assignments` statuses**. Changing any official score continues strictly through the existing `AssessmentCorrection` workflow.
- **Reviewer access isolation, eligibility & blinding:** Reviewers must be active `ASSESSOR` accounts (admins acting as assessors are excluded) with a `VERIFIED` non-expired credential matching the qualification's trade, and cannot be the assessment's original assessor (`reviewer_id <> original_assessor_user_id` DB constraint) or have verified any evidence on that assessment (`EvidenceVerification`). `is_assessor_assigned_to_worker` is left completely untouched — reviewers cannot access worker profiles, worker documents, assessor notes, gap results, or original downloads. Under `BASELINE`, rubrics and verified evidence are hidden (differences measure scoring-interface and information differences together). Under `SKILLBRIDGE`, reviewers view the rubric and processed **playback-only** copies (`variant="playback"`) of `VERIFIED` evidence items; access ends immediately on submission (`SUBMITTED`) or voiding. All comparisons remain locked until all active `SECOND` reviewers submit.
- **Consent & revocation:** Creating a reviewer assignment requires active `RESEARCH` AND `MEDIA` worker consents. If a worker later revokes either consent, all unsubmitted active assignments are immediately `VOIDED` and submitted reviews are marked `EXCLUDED` (`excluded_at` recorded; analytics exclude revoked data and surface `excluded_by_consent_count` plus `consent_exclusion_dates`).
- **Pre-discussion metrics & validation (`pingouin==0.7.0` / `scikit-learn`):** Agreement calculations pair `ORIGINAL_ASSESSOR` with `SECOND` reviewers only (`THIRD_ADJUDICATOR` and `Dispute.final_value` are excluded), never pool across scoring types (`NUMERIC_DISCRETE` weighted kappa, `NUMERIC_CONTINUOUS` `ICC(A,1)`/`ICC(C,1)` & MAD, `CATEGORICAL`/`PASS_FAIL` Cohen's or Fleiss' kappa), drop `NOT_ASSESSED` (`not_rated_by_both_count`), cluster-bootstrap 95% CIs by `assignment_id`, cache snapshots by `input_fingerprint`, withhold `BASELINE` vs `SKILLBRIDGE` condition comparisons until at least `10` assessments exist per condition, and gate `/api/v1/assessor-quality/me` on `30` scored items.
- **Simulate synthetic study data (non-production only):** Refuses `ENVIRONMENT=production`; seeds clearly flagged `is_synthetic=True` / `SYNTHETIC-` data excluded by default from real analytics and exports:

```powershell
docker compose exec backend python -m scripts.simulate_consistency_study --assessments 30
```

- **Run P20 tests:**

```powershell
docker compose exec backend pytest tests/test_consistency_stats.py tests/test_p20_quality_consistency.py -v
```

### PWA Shell, Offline Packages & Encrypted Local Vault (P21 — Part A)

- **Service worker & token security:** Auth tokens (`accessToken`, `refreshToken`) remain strictly in memory (`useAuthStore`) and are **never** written to IndexedDB, `localStorage`, `sessionStorage`, Cache Storage, or the service worker. Workbox precaches only the static app shell (`index.html`, `offline.html`, icons, and static assets), uses `CacheFirst` only for hashed `/assets/*` bundles, enforces `NetworkOnly` for all `/api/*` routes and presigned storage URLs (`X-Amz-Signature`, `:9000`, `/minio/`), and renders an empty `offline.html` fallback screen containing zero worker or API data. Service worker update prompts never reload while an assessment is open.
- **Encrypted local store (`skillbridge_offline_db`) & adaptive key wrapping:** Setup calibrates PBKDF2-SHA256 timing on the device (`>= 210,000` iterations, targeting `250–500 ms`) to derive a key-encryption key (KEK) from an alphanumeric passphrase (minimum 6 characters; longer recommended). A random 256-bit AES-GCM Data Encryption Key (DEK) encrypts every sensitive payload (`offlinePackages`, `offlineResults`, `offlineObservations`, `offlineFlags`) with a fresh 12-byte random IV and `table:recordId` associated data; passphrase changes atomically re-wrap the DEK in `vaultMeta` without re-encrypting records, alongside a random per-user 32-byte verifier. **Honest local security notice:** protection depends on passphrase strength, and the 5-attempt lockout counter is stored locally in IndexedDB and is **not** a security boundary against an attacker with offline access to the browser profile.
- **No sensitive fields in indexes & complete wipe:** Sensitive fields (`worker_display_name`, `worker_trade`, criteria, rubrics, scores, observations) are never indexed in Dexie and reside only inside AES-GCM ciphertexts. Locking first pauses in-flight uploads (`pauseForVaultLock`) so state persists before clearing the in-memory DEK. A full wipe deletes every offline table, `vaultMeta`, `skillbridge_offline_db`, `skillbridge_evidence_db`, and in-memory keys (triggered manually, on 5 failed unlock attempts, or on assessor logout).
- **Multi-tab coordination & client expiry:** `BroadcastChannel` (`skillbridge_offline_control`) locks/wipes all open tabs simultaneously, and the Web Locks API (`skillbridge_upload_queue`) ensures only one tab drives the upload queue at a time. Downloaded packages record `base_version` for conflict detection and carry a default 7-day `expires_at` (`OFFLINE_PACKAGE_TTL_DAYS`); client-side expiry is a convenience safeguard only (device clocks can change) and the server remains authoritative at sync time.
- **Known limitation — offline start not supported:** Starting a `SCHEDULED` assessment requires online connectivity for server timestamp confirmation, live consent checks, and identity check persistence. Offline preparation is offered strictly for `SCHEDULED` and `IN_PROGRESS` assignments (`GET`/`HEAD /api/v1/assessments/{id}/offline-package`). Proposed future design (P22): queue a signed local start intent and validate consents/window server-side on reconnect.
- **Testing the PWA service worker locally (no CSP weakening):** Development (`vite dev`) disables SW registration by default. Build and serve locally with `npm run build; npm run preview` (or set `VITE_ENABLE_SW=true` on a production preview build) over `http://localhost:4173`.

### Offline Assessment Scoring, Chunked Media Encryption & Connectivity Indicator (P21 — Part B)

- **Single shared validation module:** Online scoring ([AssessorChecklistPage.tsx](file:///e:/Projects/SkillBridge/frontend/src/features/assessor/AssessorChecklistPage.tsx), [AssessorStartAssessmentPage.tsx](file:///e:/Projects/SkillBridge/frontend/src/features/assessor/AssessorStartAssessmentPage.tsx)) and offline scoring ([OfflinePackageScorer.tsx](file:///e:/Projects/SkillBridge/frontend/src/features/offline/OfflinePackageScorer.tsx)) both import directly from [sharedValidation.ts](file:///e:/Projects/SkillBridge/frontend/src/features/assessments/sharedValidation.ts) (`NUMERIC` discrete rubric & continuous decimal bounds, `CATEGORICAL`, `PASS_FAIL`, `NOT_ASSESSED` rules, 1000-char observation cap, and identity-note 6-digit guard).
- **Chunked media encryption (`OF-10`) & legacy queue migration:** Evidence uploads split files into chunks (`ENCRYPTED_MEDIA_CHUNK_BYTES = 2 MB`) encrypted with the unlocked vault DEK using a fresh 12-byte random IV and positional AAD (`encryptedChunks:${localId}:${chunkIndex}/${totalChunks}`). Both SHA-256 verification and multipart part uploads stream-decrypt one chunk/slice at a time to bound RAM usage cleanly on large (100 MB+) clips and fail closed (`UPLOAD_FAILED` / `ENCRYPTED_CHUNK_TAMPERED`) without sending any bytes if chunks are swapped, dropped, or truncated. On vault setup or unlock, legacy unencrypted `queue` rows (`blob !== null && !encryptedAtRest`) are migrated in-place into `encryptedChunks` with atomic `blob = null` scrubbing (`migrateLegacyQueueItemsForUser`) so interrupted migrations safely recover on the next unlock without exposing plaintext or corrupting existing rows.
- **Health-backed connectivity & offline status indicator:** [ConnectivityBanner.tsx](file:///e:/Projects/SkillBridge/frontend/src/components/ConnectivityBanner.tsx) combines `navigator.onLine` events with a public-only `GET /api/v1/health` probe (no `Authorization` header or authenticated API calls), backs off exponentially on server failure (`5s -> 10s -> 20s -> 30s`), stops polling whenever `document.visibilityState === "hidden"`, and surfaces `Pending`, `Syncing`, `Conflict`, and `Rejected` counts, vault lock state, `Last synced` timestamp, `"All changes saved to the server"`, `"Unlock to sync"`, and **"Sync now"**.
- **Testing offline PWA & camera on a mobile phone over HTTPS:** Mobile browsers treat only `localhost` and `https://` as Secure Contexts required by Service Workers and `getUserMedia`. Keep all TLS/CSP security settings intact: either expose local preview/backend via HTTPS (for example `cloudflared tunnel --url http://localhost:4173` plus tunneled API with updated `CORS_ORIGINS`), or connect an Android device via USB debugging and forward ports `5188`/`4173` and `8000` in Chrome (`chrome://inspect/#devices`) so the phone loads `http://localhost:5188` or `http://localhost:4173`.

### Synchronisation & Conflict Handling (P22)

- **Sync protocol & authoritative server rules:**
  - `POST /api/v1/sync/push` accepts batched operations (`RESULT_UPSERT`, `FLAGS_SET`, `OBSERVATION_APPEND`) tagged with `client_batch_id`, `device_id`, `assignment_id`, per-op `client_id`, `base_version`, and optional `client_timestamp`. Inside `SyncService` ([service.py](file:///e:/Projects/SkillBridge/backend/app/modules/sync/service.py)), operations are validated and applied through the **exact same transactional scoring rules** in [scoring_service.py](file:///e:/Projects/SkillBridge/backend/app/modules/assessments/scoring_service.py) (`apply_result_in_tx`, `apply_flags_in_tx`, `apply_observation_in_tx`) under PostgreSQL row locks (`SELECT ... FOR UPDATE`). Sync never bypasses scoring validation, assigned-assessor authorization, status checks, or optimistic `version` checks, and `client_timestamp` is recorded as metadata only (far-future clocks beyond `SYNC_MAX_FUTURE_SKEW_SECONDS = 300s` are rejected; receipt ordering is always server time).
  - Within a single batch, multiple operations for the same criterion execute sequentially under row lock so later operations observe the version produced by earlier operations in the same batch.
  - When both score/outcome/observation and flags change locally before sync, the client emits a **single** `RESULT_UPSERT` carrying both value and flags; `FLAGS_SET` is used exclusively when only `is_borderline` / `needs_more_evidence` changed on an already-`SYNCED` row.
  - `GET /api/v1/sync/pull/{assignment_id}` obeys the exact same assigned-assessor rule and 30-day post-completion read window (`ASSESSOR_POST_COMPLETION_READ_DAYS`) as offline package downloads, supports `If-None-Match` / `ETag` `304 Not Modified`, and returns assignment status + `ETag` + results/observations without scoring flags, gap results, or evidence lists.
  - **What is NOT synced automatically:** Assessment `START`, official `SUBMIT` / `CORRECTION_REQUESTED` approval transitions, admin assignments, AI gap runs, and auth tokens remain strictly online actions and never sync implicitly.
- **Idempotency & partial failures:**
  - Every push batch persists a `sync_batches` row (`(assessor_id, client_batch_id)` unique) and `sync_operations` rows (`(assignment_id, client_id)` partial unique + canonical SHA-256 `op_fingerprint`). Re-sending a timed-out batch with the same `(assignment_id, client_id)` and matching `op_fingerprint` returns `DUPLICATE` without re-applying; reusing a `client_id` with a *different* `op_fingerprint` is rejected (`REJECTED` with `CLIENT_ID_REUSED`).
  - Partial batch failures confirm and mark only `APPLIED`/`DUPLICATE` items `SYNCED` locally while keeping unconfirmed/conflicting/rejected items untouched in IndexedDB. Client sync runs inside an exclusive Web Lock (`skillbridge_sync_loop`), retries `5xx`/network errors with exponential backoff and jitter, pauses cleanly on `401` (`"Sign in to sync"`) or locked vault (`"Unlock to sync"`), and backs off on `429`.
- **Conflict rules & explicit resolution (no silent overwrites):**
  - If `base_version` differs from the current `assessment_results.version` -> `CONFLICT (VERSION_MISMATCH)`.
  - If `assignment.status != "IN_PROGRESS"` (even if the client thought it was still active) -> `CONFLICT (ASSIGNMENT_SUBMITTED)` or `CONFLICT (ASSIGNMENT_NOT_IN_PROGRESS)` for both results and refused offline observations. Submitted (`SUBMITTED_BY_ASSESSOR`) assessments remain strictly immutable.
  - Cancelled assignments (`CANCELLED`): pull returns `status: "CANCELLED"` with empty `results: []` and `observations: []`; local encrypted data stays readable on the device until conflicts are resolved or the vault is wiped.
  - **Assessors resolve each conflict explicitly** on `/assessor/sync` ([OfflineSyncPage.tsx](file:///e:/Projects/SkillBridge/frontend/src/features/offline/OfflineSyncPage.tsx)) via `POST /api/v1/sync/conflicts/{id}/resolve` with side-by-side plain-text Server vs Local snapshots: `KEEP_SERVER`, `DISCARDED` (with a **Copy note text** button before discarding observation conflicts), `APPLY_LOCAL_AS_NEW` (uses current server version if unchanged since conflict; if changed again meanwhile, returns `409 Conflict` with a `fresh_conflict_id` and records the `original_client_id -> new_client_id` audit chain), or `CORRECTION_REQUESTED` (`correction_allowed: true` only for `RESULT_UPSERT` on `SUBMITTED_BY_ASSESSOR` with an existing result; otherwise blocked with `correction_blocked_reason`).
  - **Admin privacy:** Admin conflict/batch endpoints (`GET /sync/conflicts`, `GET /sync/admin/batches`) expose sync metadata only (`id`, `assignment_id`, `status`, `reason_code`, timestamps, counts) and omit worker PII, scores, observations, and snapshots. Workers receive `403` across all `/sync/*` endpoints.
- **Two-device conflict example & offline start limit:**
  1. Assessor logs in on Device A and Device B and downloads the same `IN_PROGRESS` assignment (`base_version = 1`).
  2. Both devices go offline; Device A scores criterion `C1 = 3` and Device B scores `C1 = 4`.
  3. Device A reconnects first and syncs -> accepted (`version` becomes `2`).
  4. Device B reconnects and syncs with `base_version = 1` -> server rejects silent overwrite and records an `OPEN` `VERSION_MISMATCH` conflict showing `v2 (Score: 3)` vs `base v1 (Score: 4)`.
  5. Assessor reviews both on Device B in **Sync & Conflicts** (`/assessor/sync`), enters a justification note, and clicks **Apply My Value as New** -> server applies `4` at `version = 3`, records the resolution audit trail, and marks all changes saved cleanly.
  - **Known limit — offline start:** Assessments still in `SCHEDULED` state cannot be started offline; assessors must be online to perform the start/identity/consent step.
- **Conflict data retention policy:** `SYNC_CONFLICT_RETENTION_DAYS = 180` days post-resolution (`sync_conflicts.server_snapshot` / `client_snapshot`). Automated scheduled purging is deferred to the later retention cleanup job; currently resolution records remain queryable in audit history (`RESOLVED`) and are cleared only when the assignment/vault lifecycle deletes them.
- **Manual two-device & sync verification script:**
  1. Build and serve `frontend` (`cd frontend; npm run build; npm run preview`) and ensure backend is up (`docker compose up -d`).
  2. Open Device A (regular Chrome window) and Device B (Incognito profile) at `http://localhost:4173/login`, sign in as `assessor@skillbridge.local`, set a vault passphrase, and **Download for Offline** on the same `IN_PROGRESS` assignment before going offline in both windows.
  3. Score the same criterion differently on Device A and Device B while offline.
  4. Bring Device A online -> verify auto-sync / **Sync now** succeeds (`"All changes saved to the server"`).
  5. Bring Device B online -> open **Sync & Conflicts** (`/assessor/sync`), trigger **Sync now**, verify the `VERSION_MISMATCH` conflict card renders both values side-by-side, resolve via **Apply My Value as New** with a justification note, and verify `"All changes saved to the server"` + `0` open conflicts.
  6. Test cancellation: download a fresh `IN_PROGRESS` assignment offline, score & add an observation offline, cancel the assignment via admin (`/admin/assessments`), reconnect and sync -> confirm `ASSIGNMENT_NOT_IN_PROGRESS` conflict preserves local data readably and lets you **Copy note text** before **Discard Local Edit**.

### Reports & Approval Workflow (P23)

- **Decision support, never a certificate:** Every report, API payload, PDF footer, worker screen, and public verification view carries: `"This report supports the official decision. It is not a certificate and not a pass/fail decision."` and `"AI never decides."` There are no overall `"competent"`, `"pass"`, `"fail"`, or percentage score labels anywhere.
- **Two strictly separated report templates & exclusions:**
  - **Reviewer / Assessor full report:** Built solely from immutable approved inputs (`SkillGapRun.status == "APPROVED"`, approved `TrainingPlan` items with `decision == "APPROVED"`, submitted `AssessmentResult` rows, `VERIFIED` evidence references `[id, type, verification_status, verified_at]` — never storage keys or presigned URLs, and assessor observations). Never reads `DRAFT` gap runs, automated `ScoringFlag` suggestions, P20 consistency-study/dispute records, or excluded worker PII (contact details, DOB, gender, documents, or consent history).
  - **Worker-safe report:** Accessible to the worker strictly **after** `FINAL` decision (`APPROVED`, `REJECTED`, or `REASSESSMENT_REQUIRED`), showing neutral statuses (`"Shown"`, `"Partly shown"`, `"Not yet shown"`, `"Awaiting evidence or review"`), `"Required item"` markers, number-free reasons, approved training titles, neutral decision wording, and `comment_for_worker` (plain text `<= 500` chars, previewed verbatim in Reviewer UI before save, immutable once recorded). Never exposes scores, digits from internal reasons, evidence IDs, observations, scoring flags, or internal reviewer `comment`.
  - **Tamil PDF support:** The backend and `celery-reports` worker image bundle `fonts-noto-core` (`NotoSansTamil-Regular.ttf`) and `fonts-lohit-taml`. When `worker.preferred_language == "ta"`, the worker-safe PDF renders section headers, disclaimer, neutral statuses, and decision banners in Tamil alongside the stored qualification/module titles.
- **Report snapshot determinism & PDF integrity (`content_hash` vs `pdf_sha256`):**
  - `POST /api/v1/reports/assessments/{assignment_id}/generate` computes a canonical SHA-256 `content_hash` of the immutable input snapshots (pure deterministic function in [snapshot.py](file:///e:/Projects/SkillBridge/backend/app/modules/reports/snapshot.py)) and dispatches ReportLab + QR rendering to the resource-capped `celery-reports` worker (`512m` memory limit, `60s` soft / `90s` hard timeout, criterion/observation caps `300`/`200`).
  - Re-generating when upstream data has not changed is idempotent; changing observations/approved data creates a new `version` and marks earlier versions `SUPERSEDED`. Both `content_hash` (stable snapshot identifier) and `pdf_sha256` / `worker_pdf_sha256` (exact stored PDF byte digests) are recorded: re-rendering PDF bytes may differ byte-for-byte, while `content_hash` stays constant unless upstream data changed.
- **Status flow, withdraw, and `AWARDING_REVIEWER` role separation:**
  - **Single-role boundary:** Users hold one role (`User.role_id`). `ADMIN` accounts can manage reviewer rosters (`AWARDING_REVIEWER`), revoke tokens, and view read-only report metadata, but **ADMIN can NEVER submit or decide reports**. Any administrator acting as a reviewer must hold a separate dedicated `AWARDING_REVIEWER` user account (subject to `REQUIRE_ADMIN_ASSESSOR_MFA`).
  - **Conflict-of-interest (COI) check:** Enforced both when Admin assigns a reviewer (`POST /reports/admin/assignments/{assignment_id}/reviewers`) and again when deciding (`POST /reports/{id}/decision`). Blocks the original assessor, any user who verified evidence on the assessment, consistency-study reviewers, and training reviewers (configurable via `REPORT_COI_EXCLUDED_ROLES`). Without an assigned reviewer, reports remain queued with `awaiting_reviewer_assignment = true`.
  - **Submit & withdraw concurrency:** Assessor submission requires `pdf_status == "READY"` + explicit acknowledgement checkbox and moves `GAP_ANALYSIS_DONE -> AWAITING_FINAL_DECISION`, notifying assigned reviewers minimally (`"A report is awaiting your review."`, no names/outcomes). Before a decision exists, the assessor may withdraw (`POST /reports/{id}/withdraw`) in one atomic transaction setting the report `SUPERSEDED` and returning `AWAITING_FINAL_DECISION -> GAP_ANALYSIS_DONE`; `SELECT ... FOR UPDATE` on `assessment_assignments` ensures an exact winner when withdraw and decision race.
  - **Immutable decision:** Partial unique indexes enforce at most one `SUBMITTED`/`FINAL` report and one `ReportDecision` per assignment. Recording a decision never mutates scores, evidence, gap runs, or training plans, and notifies the worker neutrally (`"A decision on your assessment has been recorded."`).
- **Public verification (`/verify/:token`), security & retention:**
  - Once `FINAL`, a 256-bit cryptographically random token is created (stored solely as a SHA-256 hash; configurable TTL `REPORT_VERIFY_TOKEN_EXPIRE_DAYS=1825` / 5 years) and embedded as a QR code + URL in the `FINAL` PDFs.
  - `GET /api/v1/verify/{token}` is unauthenticated, sets `Cache-Control: no-store` and `X-Robots-Tag: noindex, nofollow`, sends zero cookies, confirms report existence and the neutral decision only (applicable to both reviewer and worker PDF copies via `pdf_sha256` + `worker_pdf_sha256`), and omits all names, worker IDs, and scores.
  - Unknown, revoked, and expired tokens return identical uniform HTTP `404` responses (`"Verification record not found, expired, or revoked."`) using constant-time hash comparisons, and lookups audit counts/outcome/`report_id` ONLY with `ip=None, device=None`. Configure `TRUSTED_PROXY_IPS` in production so `X-Forwarded-For` per-IP rate limiting (`REPORT_VERIFY_RATE_LIMIT_PER_MINUTE=30`) cannot be spoofed by untrusted clients.
  - Generated PDFs contain personal data governed by the platform retention policy (`DATA_RETENTION_DAYS`); automated PDF purging is deferred to the scheduled retention cleanup task.
- **Manual P23 verification steps:**
  1. Ensure services are up including `celery-reports` (`docker compose up -d --build`).
  2. As Assessor, open an assignment in `GAP_ANALYSIS_DONE` with an `APPROVED` skill-gap run -> open `/assessor/candidates/:id/reports` -> **Generate Report Snapshot** -> wait for `PDF: READY` -> check acknowledgement -> **Acknowledge & Submit Report**.
  3. As Admin (`/admin/users`), create a dedicated `AWARDING_REVIEWER` account, then open `/admin/reports` and assign that reviewer to the submitted assignment (verifying COI rejection if choosing the assessor/verifier).
  4. As the assigned `AWARDING_REVIEWER`, open `/reviewer`, inspect the report snapshot, verify the **Exact Worker View Preview**, and record `APPROVED` (or test `REJECTED`/`REASSESSMENT_REQUIRED` internal comment validation).
  5. As the Worker (`/worker/reports`), confirm `"Waiting..."` disappears once decided and neutral outcome + plain-text `comment_for_worker` + Worker-Safe PDF download work cleanly with zero scores/internal comments exposed.
  6. Scan or visit `/verify/<token>` in a logged-out browser window and verify only report existence, version, neutral decision, `content_hash`, PDF digests, and disclaimer appear.

### Notifications, Appeals & Help Centre (P24)

- **Content-free notifications & zero contact leakage:**
  - All platform notifications (`NotificationService` in [service.py](file:///e:/Projects/SkillBridge/backend/app/modules/notifications/service.py)) keep templates fixed and content-free per event type and language (`en` / `ta`), with **zero** scores, approval outcomes, internal reasons, names, or document details.
  - Templates are **plain text only** (HTML/markup symbols `<`, `>` are rejected), allow only whitelisted placeholders (`{link}`, `{date}`, `{time}`), reject external URLs outside `PUBLIC_APP_BASE_URL`, and validate SMS GSM (`<= 160` chars) with UCS-2 segment warnings for Tamil Unicode. Missing/inactive Tamil templates automatically fall back to English and record `requested_language`, `rendered_language`, and `fallback_used` on `notification_deliveries`.
  - Raw emails and mobile numbers are passed only inside delivery adapters (`DevConsoleChannelProvider`, `SmtpPlainTextEmailProvider`, and `DevLogNotificationProvider` for OTPs) and are never logged or written into `AuditLog` or `notification_deliveries`. Admin views (`GET /api/v1/admin/notifications/deliveries`) display masked targets (`a***@example.com`, `******1234`), delivery counts, and error/suppression codes only — never user in-app content or template bodies, with no export endpoint.
- **Per-channel contact verification & opt-in:**
  - Login `users.otp_verified` does **not** authorise external notifications. Opting into `EMAIL`, `SMS`, or `WHATSAPP` requires verifying that exact email or mobile via `POST /api/v1/notifications/contacts/send-code` and `/confirm` (`contact_verifications`, rate-limited and expiring in `CONTACT_VERIFY_EXPIRE_MINUTES=10`, stamping `users.email_verified_at` / `users.mobile_verified_at`).
  - Changing an account's email or mobile clears the verification timestamp and revokes external opt-ins for affected channels (`invalidate_contact_verification_and_optins`).
  - Opting out takes effect immediately across queued external deliveries (`SUPPRESSED` with `NO_OPT_IN`). Permanent provider errors (e.g. `INVALID_ADDRESS`) mark deliveries `FAILED` with `last_error_code` surfaced in user settings without silently clearing `opted_in`.
- **Mandatory vs. Urgent & Quiet Hours:**
  - `SECURITY_ALERT`, `ACCOUNT_NOTICE`, and `REPORT_DECISION_RECORDED` are **mandatory IN_APP** (cannot be muted in-app), while external channels always require explicit opt-in. Urgent events (`SECURITY_ALERT`, `ACCOUNT_NOTICE`, `EVIDENCE_MALWARE_QUARANTINED`, `TEST_NOTIFICATION`) bypass quiet hours on opted-in channels but never bypass opt-in or verification.
  - Non-urgent external deliveries during configured quiet hours (default `21:00–07:00` `Asia/Kolkata`, validated IANA timezone) are deferred until quiet hours end. Changing `quiet_start`, `quiet_end`, or `timezone` recalculates `next_attempt_at` / releases queued deferred deliveries automatically.
- **Celery `notify` worker & Production Provider Setup:**
  - External deliveries run asynchronously on the dedicated `notify` Celery queue (`celery-notify` service) with exponential backoff + jitter (`NOTIFY_MAX_ATTEMPTS=5`, `NOTIFY_BASE_BACKOFF_SECONDS=30`), Redis per-user (`NOTIFY_USER_RATE_LIMIT_PER_HOUR=30`) & global (`NOTIFY_GLOBAL_RATE_LIMIT_PER_MINUTE=300`) caps, and a Redis circuit breaker.
  - In `ENVIRONMENT=development`/`test`, `DevConsoleChannelProvider` logs delivery metadata with masked targets unless `NOTIFY_PROVIDER=smtp`. In `ENVIRONMENT=production`, email uses `NOTIFY_SMTP_*` env vars (plain-text MIME only); unconfigured SMS/WhatsApp/Push adapters fail closed to `SUPPRESSED` (`ADMIN_DISABLED`) without storing secrets in the repo. Future Twilio/MSG91/FCM adapters read credentials solely from `NOTIFY_SMS_PROVIDER`/`NOTIFY_SMS_API_KEY`, `NOTIFY_WHATSAPP_*`, and `NOTIFY_PUSH_PROVIDER_URL` env vars.
- **Worker Appeals (`worker_appeals`) & Scope Boundaries:**
  - Separate from the P20 `disputes` table. Workers can appeal released outcomes only (`REPORT_DECISION` after `FINAL` report + decision, `GAP_RESULT` after `APPROVED` gap run, `TRAINING_PLAN` after `APPROVED` plan) or file `OTHER` concerns with a mandatory category (`access`, `scheduling`, `data`, `other`), capped at one active (`OPEN`/`UNDER_REVIEW`/`RESPONDED`) appeal per subject.
  - **Category routing:** `access` and `data` concerns route to `ADMIN`; `scheduling` concerns triage via `ASSESSOR`/`ADMIN` internal notes and close via `ADMIN`/`AWARDING_REVIEWER`; `REPORT_DECISION` and `other` appeals route to independent `AWARDING_REVIEWER` / `ADMIN` with COI checks blocking the deciding reviewer, original assessor, evidence verifier, consistency reviewer, or training reviewer.
  - **Plain text & non-mutation guarantee:** All appeal text rejects `<`/`>` markup and renders as plain text. Assessors may view non-decision appeals on their assignments and add internal notes (`internal_note`, hidden from workers), while only `ADMIN` or a non-COI `AWARDING_REVIEWER` may issue official worker-facing responses. Responding appends an explicit non-mutation disclaimer and **never** changes assessment scores, evidence, gap runs, training plans, reports, or decisions.
- **Retention & Rule-Based Help Centre:**
  - Notification deliveries and worker appeal records contain personal operational/free-text data governed by `DATA_RETENTION_DAYS`; automated scheduled purging belongs to the later retention cleanup job.
  - The Help Centre provides static searchable EN/TA FAQ entries and a pure rule-based **"What should I do next?"** card per role (`GET /api/v1/help/next-steps`) derived strictly from workflow states and counts, with zero AI calls and zero revealed outcome labels.
- **Manual P24 verification steps:**
  1. Start services including `celery-notify`: `docker compose up -d`.
  2. Sign in as a worker (`worker@skillbridge.local`), open **Notification Preferences** (`/notifications/preferences`), enter an email under **Verify Contact Channels**, submit verification code (check `backend` container dev logs for the masked OTP if `ENVIRONMENT=development`), confirm verification, toggle `EMAIL` opt-in, save, and click **Send test notification**. Verify in-app item in `/notifications` and masked delivery row under Admin (`/admin/notifications` -> **Deliveries**).
  3. After a `FINAL` report decision exists, visit `/worker/appeals`, submit a `REPORT_DECISION` appeal, log in as an independent `AWARDING_REVIEWER` (`/appeals`), record an internal note + official response, and log back in as the worker to verify the content-free notification alert and full plain-text response on `/worker/appeals`.

### Admin Analytics, Audit Viewer & Governance (P25)

- **Read-Only Aggregate Analytics & Small-Cell Suppression:**
  - `GET /api/v1/admin/analytics` and `GET /api/v1/admin/analytics/export` (`CSV`/`JSON`) run exclusively inside isolated `SET TRANSACTION READ ONLY` PostgreSQL sessions bounded by `ANALYTICS_STATEMENT_TIMEOUT_MS` (`5000` ms) and exclude synthetic study rows.
  - Filter parameters (`date_from`, `date_to`, `trade`, `qualification_id`, `region`) form canonical SHA-256 keys in `analytics_cache` returning `computed_at` and `cache_hit`, with rate-limited `force_refresh=true`.
  - **One shared distinct-person suppression engine (`backend/app/modules/analytics/suppression.py`):** groups, rates, medians, and ranked gaps with `0 < distinct_persons < SMALL_CELL_THRESHOLD` (default `5`, code hard minimum `3`) are suppressed (`"fewer than N"`). Complementary suppression hides the next smallest non-zero group (or table total when only one non-zero group exists) to defeat subtraction attacks. Assessor workload histograms merge adjacent buckets until every non-empty bucket holds at least `N` distinct assessors (with zero assessor names or rankings). CSV exports neutralize spreadsheet formula prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`) and log `ADMIN_ANALYTICS_EXPORTED`.
  - **Performance indexes added in migration `0022_p25_analytics_governance`:** `ix_users_created_at`, `ix_assessment_status_history_at`, `ix_evidence_status_created_at`, `ix_notification_deliveries_status_queued_at`, `ix_sync_operations_outcome_created_at`, `ix_sync_conflicts_resolved_at`, `ix_audit_logs_created_at`, and `ix_analytics_cache_computed_at`.
- **Sanitized Audit Viewer & Resumable Chain Verification:**
  - `GET /api/v1/admin/audit` uses ID keyset pagination (`cursor_id`, `direction`, capped `limit <= 100`), strips free-text payload fields (`reason`, `note`, `comment`, etc.) to `[REDACTED]`, masks email/phone strings, and audits every view (`ADMIN_AUDIT_VIEWED`) and export (`ADMIN_AUDIT_EXPORTED`).
  - `POST /api/v1/admin/audit/verify-chain` verifies `prev_hash` and SHA-256 content hashes across resumable ID-range batches (`from_id`, `to_id`, `batch_size`), reporting `"intact"` or exact `broken_at_id` + hash prefixes. Because SHA-256 chaining in PostgreSQL is **tamper-evident** rather than tamper-proof against raw database write access, administrators are advised to anchor periodic tip hashes externally (e.g., immutable WORM object storage or off-host log sink).
- **Maker-Checker Corrections (`correction_requests`) & P12/P22 Linkage:**
  - `ScoringService.apply_correction_in_tx` (used by both P12 `POST /assessments/{id}/corrections` and P22 `CORRECTION_REQUESTED` sync resolution) creates a paired `PENDING` `CorrectionRequest` so all score corrections follow the maker-checker queue (`GET/POST /api/v1/corrections`).
  - **Strict Separation & COI:** Official `RESULT` corrections can be approved/rejected **only** by an independent `AWARDING_REVIEWER` who is not the requester, assignment assessor, evidence verifier, or consistency reviewer (`ADMIN` receives `403`). Non-outcome support requests (`EVIDENCE_VERIFICATION`, `OTHER_VERIFIED_RECORD`) are decided by a separate `ADMIN` and remain `APPROVED` audit records (`applied_at=null`; auto-application not yet supported).
  - **FINAL Decision Lock:** Applying an approved `RESULT` correction routes through `AssessmentResult` + `AssessmentCorrection` (recording `applied_ref` and bumping `AssessmentResult.version`), and is **blocked (`409 Conflict`)** once a `ReportDecision` or `FINAL` report exists—requiring a formal reassessment or new report version in a future phase.
- **Safe Data Retention (`POST /api/v1/admin/retention/runs`):**
  - `RETENTION_EXECUTE_ENABLED` defaults to `false` across backend settings, `.env.example`, and `docker-compose.yml`.
  - `DRY_RUN` reports eligible row counts across **strictly 6 v1 categories**: expired `upload_sessions`, expired `QUARANTINED` object keys, `SUPERSEDED` derivative files (`playback_key`, `thumbnail_keys` only—preserving originals), resolved `sync_conflicts`, old settled `sync_operations` (`APPLIED`/`DUPLICATE`), and old `notification_deliveries`. Non-terminal assessments, records under open appeals/corrections, **worker documents, evidence originals, report PDFs, `audit_logs`, and `consents` are excluded** pending legal review.
  - `EXECUTE` requires `RETENTION_EXECUTE_ENABLED=true`, allowed `ENVIRONMENT`, a `< 24h` single-use HMAC `DRY_RUN` token, second-`ADMIN` approval (`/approve`), exact confirmation phrase (`CONFIRM PERMANENT RETENTION DELETE`), `recent_backup_confirmed=true`, written `reason`, and hard cap `RETENTION_MAX_ROWS_PER_RUN=500`.
- **System Settings & Non-Mutating AI Governance:**
  - `GET/PUT /api/v1/admin/settings` enforces code-level hard minimums (e.g. `password_min_length >= 8`, `small_cell_threshold >= 3`), requires a written reason + `AuditLog` before/after entry for security settings, and explicitly states security/session changes apply to **NEW sessions only**.
  - All 8 AI/rule engines (`skill_extraction`, `qualification_matching`, `speech_transcription`, `media_quality`, `scoring_support`, `skill_gap`, `training_recommender`, `assessor_consistency`) write privacy-free, non-blocking, volume-capped telemetry (`ai_request_log` retained `30` days + `ai_request_daily_rollup`) on a separate DB connection with zero inputs/outputs/user IDs. Retiring models or uploading evaluation records (`/admin/ai/*`) is strictly observational and never alters official outcomes.

### Priority Extras — Parts 1 to 3 (P26: `X-20`, `X-16`, `X-15`)

- **Vite & Playwright Port Move:** Frontend dev uses port `5188` (`npm run dev`), Vite preview uses port `4173` (`npm run preview`), and both `CORS_ORIGINS` defaults and `playwright.config.ts` target `5188` / `4173` outside the Windows excluded TCP range so Playwright runs without temporary `.env` edits.
- **Part 1 — Versioned Trade Packs (`X-20`):**
  - `POST /api/v1/qualifications/trade-packs/import` (`ADMIN` only, rate-limited, `dry_run` supported) and CLI `python -m scripts.import_trade_pack <file.json> [--dry-run]` validate UTF-8 JSON bundles (`<= 2 MB`), neutralise formula characters (`=`, `+`, `-`, `@`), reuse qualification/rubric validation and tree persistence, and atomically store `trade_packs`, `skill_taxonomies`, `qualification_versions` (`status='DRAFT'`, `embedding_status='PENDING'`), and optional `training` providers/modules/mappings by stable code.
  - **Canonical hash & idempotence:** `content_sha256` is computed over canonical JSON (recursively trimming/collapsing whitespace on strings and serializing with sorted keys, UTF-8, compact separators). Re-importing an identical canonical `(code, version)` replays idempotently; differing contents on an existing `(code, version)` return `409 Conflict`.
  - **Draft & Illustrative Guards:** Importing never auto-activates a version; activation stays a separate step gated on `embedding_status == 'DONE'` and refuses `is_illustrative=true` packs in `ENVIRONMENT=production`. Shipped sample bundle: [electrician_helper_illustrative.json](file:///e:/Projects/SkillBridge/data/electrician_helper_illustrative.json) (`QP-ELEC-HELPER-ILLUST-001`, clearly labelled `ILLUSTRATIVE`, Tamil strings marked `NEEDS NATIVE REVIEW`).
  - **Trade Normalisation & Non-Mutation of Existing Skills:** [registry.py](file:///e:/Projects/SkillBridge/backend/app/ai/skill_extraction/registry.py) maps known trade names and EN/TA synonyms to canonical keys, falling back to `tailoring` only for unknown trades (recorded visibly via `resolved_trade`, `taxonomy_version`, `taxonomy_fallback_used`). Switching or activating a taxonomy version **never rewrites skills already stored in `worker_skills`**.
  - **Authoring a Real Trade Pack Checklist:** (1) Start from [electrician_helper_illustrative.json](file:///e:/Projects/SkillBridge/data/electrician_helper_illustrative.json) with `"pack_schema_version": "1.0"` and `"is_illustrative": false`; (2) supply authentic domain QP/NOS codes, scoring types (`NUMERIC` discrete rubrics / `CATEGORICAL` / `PASS_FAIL`), and mark any safety-critical items; (3) provide verified English and native-speaker-reviewed Tamil synonyms; (4) verify via `?dry_run=true`; (5) commit import, wait for `embedding_status=DONE`, then review and explicitly activate.
- **Part 2 — Extended Integrity Signals (`X-16`):**
  - Strictly advisory `evidence_integrity_flags` (`DUPLICATE_HASH`, `OUTSIDE_ASSESSMENT_WINDOW`, `SHARED_DEVICE_ACROSS_WORKERS` defaulting to `N=4` distinct workers within `M=7` days at upload completion only with **no retroactive scan**, `METADATA_ODDITY` on ffprobe completion, and `REPEATED_REJECTED_EVIDENCE`) never block uploads, processing, verification, scoring, or submission.
  - Neutral UI wording (`"Worth a second look"`) explicitly notes innocent causes such as shared devices at assessment camps, device clock skew, and offline sync delays. Visible only to assigned assessors, consistency reviewers assigned to that assessment (for `VERIFIED` evidence they can already access), and `ADMIN` read-only (`GET /api/v1/admin/analytics/integrity-flags` with `SMALL_CELL_THRESHOLD` distinct-person suppression). Never exposed to workers, reports, PDFs, or notifications; `DUPLICATE_HASH` never reveals which other worker or file matched.
- **Part 3 — Accessibility Statement, Language Preferences & Known Gaps (`X-15`):**
  - Pre-first-paint synchronous initialization ([prefs-init.js](file:///e:/Projects/SkillBridge/frontend/public/prefs-init.js)) applies `skillbridge_lang` (`html[lang]` `en` / `ta` switched on load and every language change) without server calls or token storage.
  - Added skip-to-main links, `<main>` landmarks, `aria-describedby` form errors, `aria-live="polite"` save/upload announcements, `role="progressbar"` indicators, `Escape` modal dismissal, `:focus-visible` high-contrast focus rings, `prefers-reduced-motion` CSS rules, `>= 44x44px` touch targets on shell/preference buttons, and accessible names across media verification segment controls.
  - Automated checks: Vitest `axe-core` suite ([accessibility.test.tsx](file:///e:/Projects/SkillBridge/frontend/src/test/accessibility.test.tsx), running all DOM/ARIA checks with `color-contrast` disabled because `jsdom` does not compute rendered layout styles) paired with live Chromium `@axe-core/playwright` WCAG 2.1 AA audits ([accessibility-audit.spec.ts](file:///e:/Projects/SkillBridge/frontend/tests/e2e/accessibility-audit.spec.ts)).
  - **Known Accessibility Gaps:** Screen-reader testing on physical mobile TalkBack/VoiceOver devices and full native Tamil glossary review (`NEEDS NATIVE REVIEW`) remain pre-production follow-ups; some dense secondary admin analytics tables rely on horizontal scroll containers on narrow `<360px` viewports.

### Priority Extras — Parts 4 and 5 (P26: `X-03`, `X-12`)

- **Part 4 — Low-Bandwidth Mode (`X-03`):**
  - **Device-local preference ([lowDataMode.ts](file:///e:/Projects/SkillBridge/frontend/src/components/lowDataMode.ts), [LowDataToggle.tsx](file:///e:/Projects/SkillBridge/frontend/src/components/LowDataToggle.tsx)):** Stored strictly in local `localStorage` (`skillbridge_low_data_mode`, `skillbridge_low_data_dismissed`) with zero server calls and zero tokens. When `navigator.connection` reports `2g`/`slow-2g`/`3g` or `saveData=true`, [ConnectivityBanner.tsx](file:///e:/Projects/SkillBridge/frontend/src/components/ConnectivityBanner.tsx) offers a dismissible `"Slow connection detected"` prompt without ever auto-enabling the mode.
  - **Behaviour when active:** Defaults video capture to `LOW_BANDWIDTH` (`360p`), reduces upload concurrency (`1` vs `2`) and chunk size (`256 KB` vs `1 MB`), defers evidence thumbnails until explicitly clicked (`"Load preview"`), shrinks page/list sizes (`10` vs `20`; verification evidence list `25` vs `100`), slows polling (`health` `120s` vs `30s`; SSE fallback polling `15s` vs `5s`), and sets `allowBackgroundPrefetch=false`. Online/reconnect event listeners keep SSE recovery, sync, and upload resume immediate after offline periods. Server limits and evidence minimums never weaken; rejected captures surface the exact server error.
- **Part 5 — Advisory Assignment Suggestions (`X-12`):**
  - `GET /api/v1/assessments/{assignment_id}/assessor-suggestions` (`ADMIN` only, strictly read-only, rate-limited by `ASSESSOR_SUGGESTIONS_RATE_LIMIT_PER_MINUTE`) evaluates all assessors with the same rules as `assign_assessor` (active profile/user, non-self, verified credential covering window, matching trade specialisation, availability window, and zero overlap).
  - Returns **rule-based** `eligible` candidates sorted by optional coarse region match (`district/city`), lower open assignment workload count, and credential validity—alongside transparent `excluded` reasons—in [AdminAssessmentsPage.tsx](file:///e:/Projects/SkillBridge/frontend/src/features/admin/AdminAssessmentsPage.tsx). Suggestions contain **no** consistency/agreement/performance metrics, never persist, never auto-assign, and never restrict manual selection.
- **Manual Verification Steps (Parts 4 & 5):**
  1. Toggle **Low-data mode** in the header (or simulate slow 3G in DevTools Network throttling), open an in-progress assignment evidence panel, verify `360p` preset + unchanged-limits note, verify thumbnails stay deferred until **Load preview** is clicked, toggle browser offline then online, and confirm connectivity + SSE recover immediately.
  2. Sign in as `admin@skillbridge.local`, open **Assessment Assignments**, click **View rule-based suggestions** on any open assignment, inspect eligible candidates (open workload, coarse region badge, verified credential summary) and **Excluded from suggestions** reasons, verify clicking **Select** only pre-fills the selector without submitting, and confirm any manual choice remains unrestricted.

### Run Backend Locally (Optional)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```
