# SkillBridge AI
### Evidence-Based RPL Assessment and Personalised Skill-Gap Training Platform

> **Version:** 1.1 | **Type:** Project Requirements and Architecture Specification
> **Stack:** React.js · Tailwind CSS · **Python (FastAPI) backend** · Celery + Redis · PostgreSQL (+pgvector) · MinIO/S3 · FFmpeg · PWA/IndexedDB
> **Change in 1.1:** Backend unified on Python (FastAPI). Spring Boot removed. All features from v1.0 retained; AI-agent build guide added (Section 27).

---

## TABLE OF CONTENTS
1. Project Overview
2. Problem Statement and Objectives
3. Scope (In / Out)
4. Users and Roles
5. Golden Business Rules
6. System Architecture
7. Technology Stack
8. End-to-End Workflow and State Machines
9. Functional Requirements (Worker / Assessor / Admin)
10. Evidence Module (Photo, Video, Documents), Detailed
11. AI Modules
12. Skill-Gap Detection Engine
13. Assessor Consistency Analysis
14. Offline-First and Synchronisation
15. Extra Real-Life Features
16. Database Design
17. REST API Specification
18. Security, Privacy and Compliance
19. Non-Functional Requirements
20. UI Screens and Navigation
21. Project Folder Structure
22. Development Roadmap (7 Months)
23. Testing and Evaluation Plan
24. Risks and Mitigations
25. Demo Script and Acceptance Criteria
26. Glossary
27. AI Coding-Agent Build Guide (Rules and Phase Prompts)

---

## 1. PROJECT OVERVIEW

**SkillBridge AI** is an AI-assisted **Recognition of Prior Learning (RPL)** platform. Millions of workers in India have practical skills but no formal certificate. SkillBridge AI:

1. Captures what a worker *claims* to know (text or voice, Tamil/English).
2. Maps those claims to approved **NSQF** qualifications (Qualification Packs and NOS).
3. Lets an authorised **assessor** evaluate real practical skills and record **photo/video evidence**.
4. Detects the **skill gap** between required and verified competencies.
5. Recommends **only the bridge training needed**, not a full course.
6. Generates a traceable competency report for the authorised awarding body.

> **Core idea:** Recognise what the worker already knows first, then train only what is missing.

**Running example:** *Lakshmi*, a tailor with 10 years' experience and no certificate. She demonstrates stitching and measurement, but has gaps in machine maintenance and workplace safety, so she is recommended two short modules rather than a full tailoring course.

**Central flow:**
Worker declares skills → AI identifies competencies → system maps to qualification → assessor verifies practical skills with evidence → AI identifies gaps → system recommends targeted training → authorised person makes the final decision.

---

## 2. PROBLEM STATEMENT AND OBJECTIVES

### Problem
- Informal workers lack certificates despite real skills.
- Assessment is manual, paper-heavy and inconsistent between assessors.
- Evidence (photos/videos) is scattered and not linked to official criteria.
- Training is generic; workers repeat what they already know.
- Rural assessment sites often lack reliable internet.

### Objectives
| # | Objective | Measurable Target (example) |
|---|-----------|-----------------------------|
| O1 | Automate skill identification from worker descriptions | ≥ 80% extraction precision on test set |
| O2 | Map skills to approved qualifications | Correct qualification in top-3 for ≥ 85% cases |
| O3 | Link every score to criterion + verified evidence | 100% of submitted scores traceable |
| O4 | Detect gaps from *verified* results only | 0 gaps raised from unverified data |
| O5 | Reduce unnecessary training | Fewer recommended hours vs full course |
| O6 | Improve assessor agreement | Higher Kappa/ICC with rubric-guided UI vs baseline |
| O7 | Support offline assessment | Full assessment completable with no network |

---

## 3. SCOPE

### In Scope
- Three role-based applications (Worker, Assessor, Admin) on one backend.
- One pilot trade first (**Tailoring recommended**), built on real approved criteria.
- Evidence capture with **video upload**, photo, audio, documents, observations.
- Skill-gap engine, training recommendation, consistency analytics, reports.
- PWA with offline support.

### Out of Scope (initially)
- Issuing official certificates (done only by the authorised awarding body).
- Live integration with government portals (only with authorised API access; use imported data/CSV first).
- Fully automated AI video judging of competency (assistive only).
- Payments.

---

## 4. USERS AND ROLES

| Role | Purpose | Key Powers |
|------|---------|-----------|
| **Worker / Candidate** | Owns skills | Register, declare experience, confirm AI skills, view results, training |
| **Assessor** | Evaluates & verifies | Practical assessment, evidence capture/verification, scoring, review gaps |
| **Administrator** | Manages platform | Users, qualifications, assignments, training catalogue, analytics, audit |
| *(Optional)* **Awarding Body / Reviewer** | Final decision | Approve/reject assessment report |
| *(Optional)* **Training Provider** | Delivers training | Update training availability/completion |

**Rule:** Admin cannot alter official assessment outcomes without delegated authority and an audit trail.

### Role Permission Matrix
| Functionality | Worker | Assessor | Admin |
|---|---|---|---|
| View/edit own profile | ✔ | – | ✔ (manage) |
| Submit work experience | ✔ | – | – |
| Extract skills using AI | ✔ | ✔ | ✔ |
| View assigned candidates | – | ✔ | ✔ |
| Manage qualifications | – | View | ✔ |
| Assign assessors | – | – | ✔ |
| Conduct assessment | – | ✔ | Only if separately authorised |
| Upload evidence | – | ✔ | Manage access |
| Verify evidence | – | ✔ | Oversight only |
| View skill-gap report | Own | Assigned candidates | All authorised |
| Review training recommendations | View | ✔ | ✔ |
| Manage training catalogue | – | – | ✔ |
| View assessor consistency | – | Own relevant | ✔ |
| Generate assessment report | Own | Assigned | All authorised |
| Approve official certification | – | Only if delegated | Only if separately authorised |

**Security rule:** permissions are enforced in the FastAPI backend (dependencies/guards), never only by hiding buttons in React.

---

## 5. GOLDEN BUSINESS RULES

1. **Declared ≠ Verified.** Worker claims are stored separately from assessed competencies.
2. **Evidence must be linked** to Worker, Assessment, Qualification, NOS, Criterion, Assessor.
3. **Upload ≠ Verification.** The assessor must explicitly verify evidence.
4. **Gaps come from verified results only.** Missing evidence → `PENDING_VERIFICATION`, never a gap.
5. **Use official rubrics.** No invented universal pass score or scoring scale.
6. **Recommend only available, mapped training.** AI retrieves approved modules; it does not invent courses.
7. **AI never certifies.** AI assists; assessor and awarding body decide.
8. **Full audit trail** for every important action (who submitted, reviewed, verified, modified).
9. **Protect worker data**: consent, access control, encryption.
10. **Never silently overwrite** on offline sync conflicts.
11. **Backend enforces permissions**, not just hidden UI buttons.
12. **Version everything**: qualification version, rubric version, model/engine version.
13. **Keep declared skills separate** from assessed and verified competencies in the database.
14. **Similarity score ≠ eligibility.** Qualification matching is a suggestion needing human review.
15. **Admin cannot override official outcomes** without authority and audit trail.

---

## 6. SYSTEM ARCHITECTURE

### 6.1 High-Level Architecture (Python-Only Backend)

```
┌─────────────────────────────────────────────────────────────────┐
│                    CLIENT LAYER (React + Tailwind PWA)          │
│   Worker App      │     Assessor App      │     Admin App       │
│   (mobile-first)  │  (offline + camera)   │   (dashboards)      │
│        Service Worker · IndexedDB · Upload Queue · Web Speech   │
└───────────────────────────────┬─────────────────────────────────┘
                                │ HTTPS (JWT)
                      ┌─────────▼──────────┐
                      │ Nginx / API Gateway │  (TLS, rate limit, CORS)
                      └─────────┬──────────┘
                                │
┌───────────────────────────────▼─────────────────────────────────┐
│                  FASTAPI BACKEND (Modular Monolith)             │
│  auth · workers · assessors · qualifications · assessments      │
│  evidence · skillgap · training · quality · sync · reports      │
│  notifications · audit · admin · ai (in-process modules)        │
│  Pydantic schemas · SQLAlchemy · RBAC dependencies              │
└───────┬──────────────┬──────────────┬──────────────┬────────────┘
        │ SQLAlchemy   │ S3 API       │ Celery tasks │ WebSocket/SSE
┌───────▼───────┐ ┌────▼──────────┐ ┌─▼─────────────────────────┐
│ PostgreSQL    │ │ Object Storage │ │ Redis (broker, cache)     │
│ + pgvector    │ │ MinIO / S3     │ └─┬─────────────────────────┘
└───────────────┘ │ video, photo,  │   │
                  │ docs, reports  │   ▼
                  └───────────────┘ ┌──────────────────────────────┐
                                    │ CELERY WORKERS               │
                                    │ • media: FFmpeg, thumbnails, │
                                    │   hash verify, ClamAV, OpenCV│
                                    │ • ai: Whisper, SBERT, NLP    │
                                    │ • notify: SMS/email/push     │
                                    │ • reports: PDF generation    │
                                    └──────────────────────────────┘
```

### 6.2 Architectural Style
- **Modular monolith in FastAPI**: one deployable API, internally split by domain modules.
- **Celery workers** for heavy tasks (video processing, speech-to-text, embeddings, PDFs) so API requests stay fast.
- AI modules are Python packages called in-process (light rule-based logic) or via Celery (heavy models). They can be extracted into a separate service later if scale requires.
- React never touches the database or object storage credentials directly. Uploads use **pre-signed URLs** issued by the backend.

### 6.3 Request Flow (Standard)
1. React → FastAPI (JWT in `Authorization` header).
2. Dependency layer authenticates the user and checks role and resource permissions.
3. Service layer reads/writes PostgreSQL (transactions, optimistic locking).
4. Heavy work is queued to Celery; the client receives a task/status ID.
5. Worker completes the job and updates status; client is notified (polling, SSE or WebSocket).
6. Every state change writes an audit record.
7. React renders results.

### 6.4 Video Evidence Flow
```
Assessor records/selects video
   → consent check + client-side compress (optional) + SHA-256 hash
   → POST /evidence/uploads (create upload session)
   → chunked/resumable upload direct to object storage (pre-signed URLs / tus)
   → POST /evidence/uploads/{id}/complete
   → Celery media worker: magic-number check → ClamAV scan → hash verify
        → FFmpeg transcode (H.264/AAC 720p) → thumbnails → metadata → optional OpenCV quality check
   → status: UPLOADED → PROCESSING → PENDING_VERIFICATION
   → Assessor tags criterion + timestamps → Verifies / Rejects / Requests more evidence
```

### 6.5 Deployment
| Component | Dev | Production |
|-----------|-----|-----------|
| Frontend | Vite dev server | Nginx / CDN static hosting |
| Backend | Uvicorn (reload) | Gunicorn + Uvicorn workers in Docker |
| Workers | Celery local | Celery containers (separate queues: media, ai, notify, reports) |
| DB | Docker Postgres | Managed PostgreSQL with backups |
| Storage | MinIO | S3-compatible with encryption |
| Cache/Broker | Docker Redis | Managed Redis |
| Orchestration | Docker Compose | Docker Compose / Kubernetes |
| CI/CD | GitHub Actions | Build → test → image → deploy |

---

## 7. TECHNOLOGY STACK

| Layer | Technology | Purpose |
|-------|-----------|---------|
| Frontend | React.js (Vite), Tailwind CSS, React Router, TanStack Query, Zustand | UI and state |
| PWA | Workbox, Service Worker, IndexedDB (Dexie.js) | Offline support |
| Media (client) | MediaRecorder API, `getUserMedia`, tus-js-client / chunk uploader | Capture and resumable upload |
| Voice (client) | Web Speech API (fallback) | Quick voice input |
| i18n | react-i18next | Tamil + English UI (extensible) |
| Backend | **Python 3.11+, FastAPI**, Pydantic v2, Uvicorn/Gunicorn | REST APIs, validation |
| ORM / Migrations | SQLAlchemy 2.x, Alembic | Database access and versioning |
| Auth | python-jose / PyJWT, Passlib (Argon2/BCrypt), pyotp | JWT, hashing, OTP/MFA |
| API docs | FastAPI OpenAPI / Swagger UI | Documentation |
| Background jobs | Celery + Redis (Flower for monitoring) | Async processing |
| Real-time | FastAPI WebSocket / Server-Sent Events | Upload/processing status |
| NLP | spaCy, Hugging Face Transformers, Sentence-BERT (multilingual MiniLM) | Skill extraction, matching |
| Speech | faster-whisper / OpenAI Whisper | Tamil/English voice → text |
| Video AI (optional) | OpenCV, YOLO (Ultralytics), MediaPipe | Quality check, tool/posture assist |
| Statistics | scikit-learn, statsmodels, pingouin, scipy | Cohen's Kappa, ICC |
| Database | PostgreSQL 15+, pgvector | Relational + vector similarity |
| Storage | MinIO / AWS S3 (boto3) | Evidence files |
| Media processing | FFmpeg (ffmpeg-python) | Transcoding, thumbnails |
| Security | Argon2/BCrypt, TLS, AES-256 at rest, ClamAV (pyclamd) | Protection |
| Reports | WeasyPrint / ReportLab, Jinja2 | PDF reports |
| Notifications | SMTP email, SMS (Twilio/MSG91), FCM push, WhatsApp (optional) | Alerts |
| Monitoring | Prometheus, Grafana, Sentry, structured logging | Observability |
| Testing | Pytest, httpx, Testcontainers, Jest/Vitest, Playwright/Cypress | QA |
| Code quality | Ruff, Black, mypy, pre-commit | Consistency |
| DevOps | Docker, Docker Compose, GitHub Actions | CI/CD |

**Why Python-only:** all AI/ML libraries are native Python, so there is one language, one codebase, no inter-service glue, and faster delivery.

---

## 8. END-TO-END WORKFLOW AND STATE MACHINES

### 8.1 Master Workflow
```
 1. ADMIN prepares qualifications, rubrics, training catalogue, assessors
 2. WORKER registers + consent
 3. WORKER submits experience (text / voice / documents)
 4. AI extracts skills → WORKER confirms (declared skills)
 5. AI matches NSQF qualification → WORKER/ASSESSOR review
 6. ADMIN assigns authorised ASSESSOR (date, venue/mode)
 7. ASSESSOR reviews profile + official criteria
 8. ASSESSOR conducts practical assessment, scores per criterion
 9. ASSESSOR records evidence (VIDEO / photo / docs / notes) mapped to criteria
10. ASSESSOR verifies evidence
11. AI-assisted scoring review (missing evidence, borderline, inconsistency flags)
12. AI skill-gap detection (verified results only)
13. AI recommends bridge training → ASSESSOR reviews/approves
14. WORKER views report + training plan
15. Training → reassessment (optional loop)
16. Report generated → AUTHORISED BODY final decision
```

### 8.2 Detailed Stages (Lakshmi Example)
| Stage | Actor | Action | Output |
|---|---|---|---|
| 1 | Admin | Import qualifications, QP, NOS, criteria, rubrics, training, assessors | Platform ready |
| 2 | Worker | Register, consent, complete profile, select trade, 10 yrs experience | Worker ID, profile |
| 3 | AI | Extract skills from text/voice; worker confirms | Declared skills |
| 4 | AI | Retrieve confirmed skills, compare to NOS via embeddings, apply rules, rank | Qualification suggestion + NOS |
| 5 | Admin | Check qualification, assign authorised assessor, set date/venue | Assessment ID, notifications |
| 6 | Assessor | Review profile, skills, QP/NOS, criteria; prepare checklist | Ready to assess |
| 7 | Assessor | Observe tasks: measure fabric, stitch, operate machine, maintenance, safety; score + notes | Draft results |
| 8 | Assessor | Upload video/photo evidence, map to criteria, verify | Traceable evidence |
| 9 | AI | Highlight missing evidence, borderline scores, inconsistencies | Review flags |
| 10 | AI | Compare required vs verified | Skill-gap report |
| 11 | AI | Retrieve mapped training, check prerequisites/availability, rank | Training plan |
| 12 | Worker | View results, comments, recommended courses | Dashboard |
| 13 | Worker/Assessor | Training, completion evidence, reassessment, retain old and new results | Updated competency profile |
| 14 | System | Generate report with approval history | PDF for awarding body |

### 8.3 Assessment Status Machine
```
DRAFT → PROFILE_SUBMITTED → QUALIFICATION_UNDER_REVIEW → ASSESSMENT_ASSIGNED
 → SCHEDULED → IN_PROGRESS → SUBMITTED_BY_ASSESSOR → UNDER_REVIEW
 → GAP_ANALYSIS_DONE → AWAITING_FINAL_DECISION → APPROVED | REJECTED | REASSESSMENT_REQUIRED
```
Worker-facing labels: Profile incomplete · Experience submitted · Qualification under review · Assessment assigned · Assessment scheduled · Assessment in progress · Assessment submitted · Awaiting final decision.

### 8.4 Evidence Status Machine
```
UPLOADING → UPLOADED → PROCESSING → PENDING_VERIFICATION
   → VERIFIED | REJECTED | ADDITIONAL_EVIDENCE_REQUIRED
   → (if replaced) SUPERSEDED   [originals never deleted, only superseded]
```

### 8.5 Competency Status
`DEMONSTRATED` · `PARTIALLY_DEMONSTRATED` · `GAP_IDENTIFIED` · `PENDING_VERIFICATION`

### 8.6 Information Flow Between Roles
| Action | User | Receives result |
|---|---|---|
| Submit experience | Worker | AI, Assessor |
| Confirm extracted skills | Worker | Matching engine |
| Select qualification | Worker / reviewer | Assessor |
| Assign assessment | Admin | Assessor, Worker |
| Record practical scores | Assessor | Backend, AI |
| Upload/verify evidence | Assessor | Evidence module, Gap engine |
| Identify gaps / recommend courses | AI | Worker, Assessor |
| Review recommendations | Assessor | Worker |
| Manage qualification data | Admin | Entire application |
| Generate report | Application | Authorised users |
| Approve official outcome | Authorised authority | Worker and relevant users |

---

## 9. FUNCTIONAL REQUIREMENTS

Priority: **M** = Must, **S** = Should, **C** = Could

### 9.1 Worker Module

| ID | Requirement | Pri |
|----|-------------|-----|
| W-01 | Register with name, mobile, email, password, location, preferred language; OTP verification | M |
| W-02 | Login, logout, forgot/reset password | M |
| W-03 | Consent capture (data, photo, video recording, AI processing, research use) with timestamp and version | M |
| W-04 | Profile management and completion indicator | M |
| W-05 | Enter trade, years of experience, past roles, employer details, daily activities | M |
| W-06 | Describe work in text **or voice (Tamil/English)**; original description stored | M |
| W-07 | Upload supporting documents/certificates/photos of past work | S |
| W-08 | Save experience as draft; edit submitted experience | S |
| W-09 | View AI-extracted skills; confirm, edit, add, remove | M |
| W-10 | View suggested qualifications with code, NSQF level, QP, NOS, outcomes, criteria; compare suggestions | M |
| W-11 | Express preferred qualification / request assessor review | S |
| W-12 | View assessment status, assigned assessor (where permitted), date, venue/mode, instructions, required documents | M |
| W-13 | Request rescheduling (if allowed); view pending actions | S |
| W-14 | Receive notifications (SMS/in-app/push) for each major stage | M |
| W-15 | View competency results and skill-gap report (only after verification) | M |
| W-16 | View assessor feedback released to worker; cannot edit scores or verification | M |
| W-17 | View recommended bridge training: reason, competency addressed, duration, mode, prerequisites, centres | M |
| W-18 | Enrol / request enrolment, track training progress, view training history | S |
| W-19 | Upload training completion proof | S |
| W-20 | Download competency/assessment report (PDF) | M |
| W-21 | View approval status and certificate details (as updated by authority); view assessment history | S |
| W-22 | View (not edit) evidence videos linked to own results | S |
| W-23 | Dispute / appeal a result with reason | S |
| W-24 | Help, FAQ, multilingual support | S |
| W-25 | Download/delete personal data (privacy rights) | S |

### 9.2 Assessor Module

| ID | Requirement | Pri |
|----|-------------|-----|
| A-01 | Secure login with credential/authorisation validity check | M |
| A-02 | Dashboard: assigned, pending, scheduled, in-progress, completed, pending verification, reassessment requests, notifications | M |
| A-03 | Candidate list with search/filter (trade, qualification, status) | M |
| A-04 | View candidate profile, experience, declared and AI-extracted skills, documents, previous assessment history | M |
| A-05 | Review selected qualification, QP, NOS, outcomes, criteria, approved version; flag mismatch or request more information | M |
| A-06 | Schedule/reschedule assessment; set location and mode; view availability and required equipment; send instructions | S |
| A-07 | Practical task checklist with official criteria and rubric | M |
| A-08 | Enter criterion-wise score/outcome per official scheme; save draft; submit; flag borderline | M |
| A-09 | Record observations/notes (text + voice) per criterion | M |
| A-10 | **Capture or upload video evidence** mapped to task/criterion | M |
| A-11 | Capture/upload photos, audio and documents; view evidence history | M |
| A-12 | **Timestamp-tag a video** (e.g., 02:15–02:50 shows machine threading) | S |
| A-13 | Verify / reject / request more evidence with comments; maintain verification history | M |
| A-14 | AI review panel: missing evidence, low/borderline scores, inconsistencies, suggested criteria for review | M |
| A-15 | Review AI skill-gap report with explanations; add comments; correct via authorised process; approve or return | M |
| A-16 | Review/approve/reject training recommendations (with reason); check prerequisites/availability; suggest alternatives; forward plan to worker | M |
| A-17 | Independent second-assessor scoring for consistency study | M |
| A-18 | View disagreements and resolve with recorded reason | M |
| A-19 | Generate and submit assessment report; track approval status | M |
| A-20 | Assessment history, reassessment initiation, compare old vs new, view training completion evidence | S |
| A-21 | Full offline assessment + sync (download assessments/checklists, offline scores/observations/evidence, IndexedDB, conflict detection) | M |
| A-22 | Candidate identity check (ID photo/liveness at start) | S |
| A-23 | Digital signature/e-sign of assessment declaration | S |

### 9.3 Administrator Module

| ID | Requirement | Pri |
|----|-------------|-----|
| D-01 | Admin login with MFA | M |
| D-02 | Dashboard KPIs: total workers, assessors, qualifications, assessments, pending/completed, pending verification, gaps, recommendations, notifications | M |
| D-03 | User CRUD, search, activate/deactivate, role assignment, reset access, permissions, activity history | M |
| D-04 | Assessor registration, credential verification, qualifications, trade specialisation, availability, performance, completion and scoring-difference monitoring | M |
| D-05 | Import/manage qualifications, QP, NOS, learning outcomes, criteria, rubrics (CSV/JSON) from NQR/approved sources | M |
| D-06 | Qualification versioning (activate/retire outdated versions) | M |
| D-07 | Create assessment assignments, schedule, locations, assign authorised assessors, configure approved checklists | M |
| D-08 | Monitor assessment progress, pending evaluations, review submitted reports, track reassessment requests | M |
| D-09 | Evidence management: view records, storage references, access control, status, rejected/missing evidence, retention policy, access history | M |
| D-10 | Training catalogue CRUD; competency → training mapping; descriptions, duration, prerequisites, resources, completion tracking | M |
| D-11 | Training provider/centre management and availability | S |
| D-12 | AI configuration and monitoring: extraction settings, matching models, request logs, failures, model versions, evaluation results, recommendation accuracy | S |
| D-13 | Assessor consistency analytics dashboard and export | M |
| D-14 | Reports and exports (CSV/PDF/Excel): registrations, trade/qualification-wise, completion, competency, skill-gap statistics, training, reassessment, system activity | M |
| D-15 | Audit logs, security settings (RBAC, password/session policy), backup status, error monitoring | M |
| D-16 | Controlled correction workflow (maker–checker approval); admin cannot change outcomes via AI config | S |
| D-17 | Notification template and configuration management | C |
| D-18 | Consent and data-retention management | S |

---

## 10. EVIDENCE MODULE (PHOTO, VIDEO, DOCUMENTS)

> This is the **core module**. Video evidence upload is a first-class feature.

### 10.1 Evidence Types
| Type | Formats | Max size (configurable) | Example |
|------|---------|------------------------|---------|
| **Video** | MP4, MOV, WebM, 3GP | 500 MB / 10 min per clip | Practical demonstration |
| Photo | JPG, PNG, HEIC | 15 MB | Finished garment, workstation |
| Audio | MP3, M4A, WebM | 50 MB | Oral questioning / viva |
| Document | PDF, DOCX, JPG | 20 MB | Employer letter, old certificate |
| Observation note | Text/voice | n/a | Assessor remarks |
| Practical score sheet | Structured form | n/a | Criterion scores |

### 10.2 Video Upload Requirements

| ID | Requirement | Pri |
|----|-------------|-----|
| E-01 | Record video directly in browser/app (camera) or select existing file | M |
| E-02 | **Resumable chunked upload** (tus protocol or S3 multipart) that survives network drops | M |
| E-03 | Upload progress bar, pause/resume/retry/cancel | M |
| E-04 | **Background upload queue**: assessment continues while videos upload | M |
| E-05 | **Offline capture**: save video blob to IndexedDB; auto-upload on reconnect | M |
| E-06 | Client-side compression option for low-bandwidth (resolution/bitrate presets) | S |
| E-07 | SHA-256 hash computed client-side and re-verified server-side (integrity proof) | M |
| E-08 | Server-side virus scan and file-type (magic number) validation | M |
| E-09 | Server transcoding to H.264/AAC 720p + original retained; adaptive HLS optional | S |
| E-10 | Auto-generated thumbnails and duration/resolution/codec metadata | M |
| E-11 | Mandatory mapping: Worker → Assessment → Qualification → NOS → Criterion | M |
| E-12 | **Timestamp tags**: link video segments to specific criteria | S |
| E-13 | Capture metadata: device ID, capture time, GPS (with consent), uploader | M |
| E-14 | Visible optional watermark (candidate ID, assessment ID, date/time) | S |
| E-15 | Playback with speed control, seek, frame-step, fullscreen | M |
| E-16 | Assessor annotations/comments at specific timestamps | S |
| E-17 | Verification actions: Verify / Reject / Request more evidence + comment | M |
| E-18 | Duplicate detection (same hash cannot be reused for another candidate) | S |
| E-19 | Original evidence immutable; replacement creates a new version | M |
| E-20 | Signed, expiring URLs for viewing (no public links) | M |
| E-21 | Access log: who viewed/downloaded what and when | M |
| E-22 | Retention policy and secure deletion after configured period | S |
| E-23 | Candidate consent check before recording starts | M |
| E-24 | Blur/redact option for bystanders or sensitive documents | C |
| E-25 | Live recording guidance overlay: "Task 3: Machine threading – criterion PC4" | S |
| E-26 | Multiple clips per criterion; clip ordering | M |
| E-27 | Evidence completeness meter per assessment (criteria with/without evidence) | M |
| E-28 | Optional liveness/identity verification at start of video | C |

### 10.3 Evidence Metadata Record
```json
{
  "evidence_id": "EV-2026-000123",
  "worker_id": 101,
  "assessment_id": 55,
  "qualification_version_id": 7,
  "nos_id": "NOS-xx",
  "criterion_id": 912,
  "type": "VIDEO",
  "file_ref": "s3://evidence/2026/12/EV-2026-000123.mp4",
  "sha256": "ab12...ff",
  "duration_sec": 184,
  "captured_at": "2026-12-02T10:41:00+05:30",
  "captured_by_assessor_id": 12,
  "device_id": "dev-7a1",
  "geo": {"lat": 11.0, "lng": 76.9, "consented": true},
  "segments": [{"start": 20, "end": 95, "criterion_id": 912}],
  "status": "PENDING_VERIFICATION",
  "verified_by": null,
  "verification_comment": null,
  "version": 1
}
```

### 10.4 Evidence Traceability Engine
```
Assessment Result ──► Criterion ──► Evidence (video/photo/doc) ──► Verification
        │                                                              │
        └────────────────► Skill-Gap Result ◄──────────────────────────┘
                                   │
                          Training Recommendation
```
Each gap and recommendation can display **"Why?"**: the criterion, score, and clickable video segment.

### 10.5 Evidence Upload UX (Assessor)
1. Open task → official criterion shown.
2. Tap **Record Video** (or **Upload**).
3. Consent check ✔ → recording with overlay (task, criterion, timer).
4. Stop → preview → choose criterion tags / timestamps.
5. Save → goes to upload queue (works offline).
6. Status chip: *Queued → Uploading 63% → Processing → Pending verification*.
7. Verify later or immediately.

### 10.6 Evidence Statuses and Rules
- Statuses: Uploaded · Pending verification · Verified · Rejected · Additional evidence required · Superseded.
- Evidence uploaded does **not** prove competency until the assessor verifies it.
- A photograph alone cannot prove competency; it must be linked to a criterion.

---

## 11. AI MODULES

> All AI output is **advisory**. Every AI result stores model version, confidence, input reference and timestamp.

### 11.1 Skill Extraction (NLP)
- **Input:** text or transcribed voice (Tamil/English).
- **Process:** language detection → normalisation/translation → NER + keyword + embedding match against skill taxonomy → confidence scoring.
- **Output:**
```json
{"skills":[{"name":"Fabric measurement","confidence":0.91,"source_span":"measure fabric"}]}
```
- Worker confirms/edits. Stored as `DECLARED`/`CONFIRMED` (not verified).

### 11.2 Speech-to-Text
- faster-whisper in a Celery `ai` queue; supports Tamil and English; worker can correct transcript before submission.

### 11.3 Qualification Matching
- Sentence-BERT embeddings of worker skills vs qualification NOS/performance criteria (pgvector similarity).
- Apply rule filters (trade, eligibility, experience, active version).
- Return top-N with similarity and matched/unmatched NOS.
- Similarity is **not** eligibility proof; a human reviews.

### 11.4 AI-Assisted Scoring Support
- Highlights: missing evidence, criteria without scores, borderline/low scores, mismatch between score and notes, unusual scoring patterns.
- Never writes the official score.

### 11.5 Optional Video Assistance (Advanced Prototype)
| Capability | Tool | Output |
|-----------|------|--------|
| Video quality check (dark, blurry, shaky, muted) | OpenCV | "Video too dark. Re-record?" |
| Key-frame extraction | OpenCV/FFmpeg | Thumbnails per task |
| Object/tool presence (machine, scissors, tape) | YOLO | Suggested tags |
| Hand/posture detection (safety posture) | MediaPipe | Assist flag only |
| Speech transcription | Whisper | Searchable transcript |
| Auto-summary of video segment | LLM (optional) | Draft note for assessor |

> Assistive only. Assessor decides.

### 11.6 Recommendation Engine
Retrieve approved modules mapped to verified gaps; rank by gap severity → competency match → prerequisites → availability/location → duration → delivery mode → language.

### 11.7 Assessor Consistency Analytics
See Section 13.

### 11.8 AI Governance
- Model registry (name, version, date, metrics).
- Rule-based fallback if AI/worker queue is down.
- Human override with reason logged.
- Evaluate bias across language/gender/region.
- AI config changes cannot change official outcomes.

---

## 12. SKILL-GAP DETECTION ENGINE

### 12.1 Definition
**Skill gap = Required competencies − Verified competencies.** A competency with missing evidence is not automatically a gap; it may need further assessment first.

### 12.2 Inputs
- Approved qualification competencies and rubric (versioned).
- Verified assessment results.
- Evidence verification status.

### 12.3 Status Rules
| Condition | Status | Next Action |
|-----------|--------|-------------|
| No result / evidence unverified / mandatory evidence missing | `PENDING_VERIFICATION` | Request evidence or reassessment |
| Verified score ≥ required | `DEMONSTRATED` | No training needed |
| Verified 0 < score < required | `PARTIALLY_DEMONSTRATED` | Targeted improvement |
| Verified score = 0 / not demonstrated | `GAP_IDENTIFIED` | Bridge training |

> Qualification-specific rules override: categorical, mandatory/critical, and safety-critical criteria are not always simple numeric comparisons.

### 12.4 Reference Logic (Python)
```python
def detect_skill_gaps(required, assessed):
    results = []
    for c in required:
        r = assessed.get(c["id"])
        if r is None or not r["verified"] or not r["evidence_verified"]:
            status = "PENDING_VERIFICATION"
        elif r["score"] >= c["required_level"]:
            status = "DEMONSTRATED"
        elif r["score"] > 0:
            status = "PARTIAL_GAP"
        else:
            status = "GAP_IDENTIFIED"
        if c.get("mandatory") and status != "DEMONSTRATED":
            status = "CRITICAL_" + status
        results.append({"competency_id": c["id"], "status": status,
                        "required": c["required_level"], "score": r and r["score"],
                        "evidence_ids": r and r["evidence_ids"]})
    return results
```

### 12.5 Output Stored
`skill_gap_results` with qualification version, rubric version, assessment ID, evidence IDs, engine version, generated_at, reviewed_by.

### 12.6 Worked Example
| Competency | Required | Assessed | Status |
|-----------|---------|---------|--------|
| Fabric measurement | 2 | 2 | Demonstrated |
| Basic stitching | 3 | 3 | Demonstrated |
| Machine operation | 3 | 2 | Partial gap |
| Machine maintenance | 3 | 1 | Partial gap |
| Workplace safety | 2 | 0 | Gap |
*(Illustrative; real values come from the approved rubric.)*

### 12.7 Recommendation Flow
Verified gaps → find mapped modules → check prerequisites/availability → rank → assessor review → worker view. No training for demonstrated competencies; no recommendation for items merely pending verification.

---

## 13. ASSESSOR CONSISTENCY ANALYSIS

### 13.1 Method
- Two or more assessors independently score the **same demonstration** (live or from stored video).
- Scores are blinded until all submit.
- System compares per criterion.

### 13.2 Metrics
| Data type | Metric |
|-----------|--------|
| Categorical (Competent/Not yet) | Cohen's Kappa (2 raters), Fleiss' Kappa (3+) |
| Ordinal/numeric | ICC (choose the appropriate model), weighted Kappa |
| General | Mean absolute difference, % exact agreement, disputed-criteria ranking |

### 13.3 Workflow
```
Assessor A scores ─┐
                   ├─► Compare ─► Disagreement? ─► Show rubric + evidence + video segment
Assessor B scores ─┘                                  │
                                                      ▼
                                       Discussion / third assessor → final recorded score + reason
```

### 13.4 Research Design
- **Baseline:** assessors score using paper/unstructured notes.
- **Intervention:** rubric-guided, evidence-linked SkillBridge interface.
- **Compare:** Kappa/ICC between conditions with confidence intervals.

### 13.5 Dashboards
Agreement trend, assessor-wise analytics, most disputed criteria, rubric ambiguity heatmap, quality trend, exportable quality reports. Used for quality improvement, not punishment.

---

## 14. OFFLINE-FIRST AND SYNCHRONISATION

### 14.1 Requirements
| ID | Requirement |
|----|-------------|
| OF-01 | Installable PWA with service worker caching of app shell |
| OF-02 | Download assigned assessments, candidate data, qualification checklists before going offline |
| OF-03 | Store scores, notes, evidence blobs in IndexedDB (Dexie) |
| OF-04 | Visible connectivity + sync status indicator |
| OF-05 | Background sync queue with retry/backoff |
| OF-06 | Large video: chunked upload resume after reconnect |
| OF-07 | Each record carries `client_id (UUID)`, `device_id`, `version`, `updated_at` |
| OF-08 | Conflict detection (version mismatch) → **never silent overwrite** |
| OF-09 | Conflict resolution UI: keep local / keep server / merge, with audit entry |
| OF-10 | Local encryption of sensitive cached data; auto-wipe on logout/timeout |
| OF-11 | Storage quota monitor and "free up space" after confirmed sync |
| OF-12 | Audit history retained across offline/online transitions |

### 14.2 Sync Algorithm (simplified)
1. Client pulls changes since `last_sync_token`.
2. Client pushes local operations (idempotent via `client_id`).
3. Server compares `version`; accepts or returns `409 CONFLICT` with server copy.
4. Client resolves; resubmits.
5. Server writes audit record.
6. Media uploads continue independently.

---

## 15. EXTRA REAL-LIFE FEATURES (VALUE ADDITIONS)

| # | Feature | Why It Matters in Real Life | Pri |
|---|---------|----------------------------|-----|
| X-01 | **Voice-first interface in Tamil/Hindi/English** with text-to-speech reading of instructions | Many workers have low literacy | M |
| X-02 | **WhatsApp/SMS notifications and OTP login** | Workers rely on phones, not email | S |
| X-03 | **Low-bandwidth mode** (compressed video, lite UI) | Rural connectivity | M |
| X-04 | **Aadhaar-free identity verification** option (ID photo + face match with consent) | Prevent impersonation, protect privacy | S |
| X-05 | **Proctoring-lite for remote assessment** (live video link, screenshot/clip capture) | Remote/hybrid RPL | C |
| X-06 | **Digital skill passport / portfolio** (QR-verifiable summary of verified competencies) | Employers can verify quickly | S |
| X-07 | **Job and employer matching** based on verified competencies | Turns recognition into employment | C |
| X-08 | **Training centre locator + map + seat availability** | Practical training access | S |
| X-09 | **Micro-learning video lessons** for each gap with short quiz | Immediate bridge learning | S |
| X-10 | **Progress tracker and reassessment auto-scheduler** | Closes the training loop | S |
| X-11 | **Appeal/grievance workflow** | Fairness and trust | S |
| X-12 | **Assessor workload balancing and geo-based auto-assignment** | Efficient scheduling | S |
| X-13 | **Batch assessment mode** (many candidates in one session) | Real camps assess groups | S |
| X-14 | **Employer/reference verification link** (employer confirms work history by link/OTP) | Strengthens declared experience | C |
| X-15 | **Accessibility** (large fonts, high contrast, screen-reader labels, voice navigation) | Inclusion | M |
| X-16 | **Fraud detection** (duplicate video hash, reused footage, metadata tampering flags) | Integrity | S |
| X-17 | **Tamper-evident audit** (hash-chained audit log; optional blockchain anchoring) | Trust for awarding body | C |
| X-18 | **Question-based oral assessment** (audio recorded answers to scenario questions) | Tests theory knowledge too | S |
| X-19 | **Auto-generated assessor checklist from NOS** (editable template for new trades) | Scale to more trades | S |
| X-20 | **Multi-trade extensibility via configuration** (trade packs: qualification + rubric + training JSON) | Expand beyond tailoring | M |
| X-21 | **Analytics for policy makers** (skill-gap heatmaps by district/trade) | Government/sector planning | S |
| X-22 | **Data export in standard formats** (CSV/JSON/PDF) for awarding body | Interoperability | M |
| X-23 | **Chatbot helper** ("What should I do next?") grounded in the user's status | Guides non-technical users | C |
| X-24 | **Safety-critical flag** (failure in safety criterion blocks "competent" regardless of total) | Real RPL rule | M |
| X-25 | **Video clip share with consent** (expiring link to awarding-body reviewer) | Moderation/review | S |

---

## 16. DATABASE DESIGN

### 16.1 Table Groups
| Group | Tables |
|-------|--------|
| Auth | `users`, `roles`, `permissions`, `user_roles`, `refresh_tokens`, `consents` |
| Worker | `worker_profiles`, `work_experiences`, `worker_skills`, `worker_documents` |
| Assessor | `assessor_profiles`, `assessor_credentials`, `assessor_availability` |
| Qualification | `qualifications`, `qualification_versions`, `qualification_packs`, `qualification_nos`, `performance_criteria`, `rubrics`, `rubric_levels` |
| Assessment | `assessment_assignments`, `assessment_tasks`, `assessment_results`, `assessor_observations` |
| Evidence | `evidence`, `evidence_segments`, `evidence_criteria_mapping`, `evidence_verifications`, `evidence_access_logs`, `upload_sessions` |
| AI | `ai_extraction_results`, `qualification_matches`, `skill_gap_results`, `ai_model_registry`, `ai_request_logs` |
| Training | `training_modules`, `training_providers`, `competency_training_map`, `training_recommendations`, `training_enrolments`, `training_completions` |
| Quality | `assessor_reviews`, `assessor_agreement_results`, `disputes`, `reassessment_records` |
| System | `notifications`, `audit_logs`, `sync_records`, `sync_conflicts`, `system_settings` |

### 16.2 Key Tables (Core Columns)

```sql
users(id, name, mobile, email, password_hash, role, status, language, created_at)

worker_profiles(id, user_id FK, trade, years_experience, location, dob, gender, consent_id)

worker_skills(id, worker_id FK, skill_name, source ENUM('AI','MANUAL'), confidence,
              status ENUM('DECLARED','CONFIRMED','REMOVED'), created_at)

qualifications(id, code, title, nsqf_level, sector, status)
qualification_versions(id, qualification_id FK, version, effective_from, effective_to, is_active)
qualification_nos(id, version_id FK, nos_code, title)
performance_criteria(id, nos_id FK, description, max_score, required_level, mandatory BOOLEAN,
                     safety_critical BOOLEAN, scoring_type ENUM('NUMERIC','CATEGORICAL','PASS_FAIL'),
                     embedding VECTOR(384))

assessment_assignments(id, worker_id, assessor_id, qualification_version_id, mode, scheduled_at,
                       venue, status, created_by)
assessment_results(id, assignment_id FK, criterion_id FK, score, outcome, observation,
                   entered_by, entered_at, version, client_id)

evidence(id, assignment_id, worker_id, criterion_id, type ENUM('VIDEO','PHOTO','AUDIO','DOC'),
         storage_key, sha256, size_bytes, duration_sec, mime, captured_at, captured_by,
         device_id, geo, status, version, supersedes_id, created_at)
evidence_segments(id, evidence_id FK, start_sec, end_sec, criterion_id, note)
evidence_verifications(id, evidence_id FK, verifier_id, decision, comment, decided_at)
upload_sessions(id, evidence_id, total_chunks, received_chunks, status, expires_at)

skill_gap_results(id, assignment_id, criterion_id, required_level, assessed_score, status,
                  evidence_ids JSONB, engine_version, qualification_version_id, generated_at,
                  reviewed_by, reviewed_at)

training_modules(id, title, description, duration_hours, mode, language, prerequisites,
                 provider_id, active)
competency_training_map(id, criterion_id OR nos_id, module_id, relevance_weight)
training_recommendations(id, worker_id, gap_id, module_id, rank, status, reviewed_by)

assessor_reviews(id, assignment_id, assessor_id, criterion_id, score, submitted_at, blinded BOOLEAN)
assessor_agreement_results(id, assignment_id, metric, value, ci_low, ci_high, computed_at)

audit_logs(id, actor_id, action, entity, entity_id, old_value JSONB, new_value JSONB,
           ip, device, prev_hash, hash, created_at)
```

### 16.3 Key Relationships
```
USERS 1─1 WORKER_PROFILES 1─* WORK_EXPERIENCES
WORKER_PROFILES 1─* WORKER_SKILLS
QUALIFICATIONS 1─* QUALIFICATION_VERSIONS 1─* NOS 1─* PERFORMANCE_CRITERIA
ASSESSMENT_ASSIGNMENTS 1─* ASSESSMENT_RESULTS *─1 PERFORMANCE_CRITERIA
PERFORMANCE_CRITERIA 1─* EVIDENCE 1─* EVIDENCE_VERIFICATIONS
ASSESSMENT_RESULTS → SKILL_GAP_RESULTS → TRAINING_RECOMMENDATIONS *─1 TRAINING_MODULES
```
**Chain of traceability:** `Result → Evidence → Verification → Gap → Recommendation`.

---

## 17. REST API SPECIFICATION

All endpoints are served by FastAPI under `/api/v1`. AI features are exposed through the same API (implemented as internal Python modules; heavy jobs run in Celery and return a task ID).

| Module | Endpoint | Method | Role |
|--------|----------|--------|------|
| Auth | `/auth/register` | POST | Public |
| | `/auth/login` | POST | Public |
| | `/auth/otp/send`, `/auth/otp/verify` | POST | Public |
| | `/auth/refresh`, `/auth/logout` | POST | Any |
| | `/auth/password/forgot`, `/auth/password/reset` | POST | Public |
| Consent | `/consents` | GET/POST | Auth'd |
| Worker | `/workers/me` | GET/PUT | Worker |
| | `/workers/me/experience` | GET/POST/PUT | Worker |
| | `/workers/me/documents` | GET/POST | Worker |
| | `/workers/me/skills` | GET/PUT | Worker |
| | `/workers/{id}/competencies` | GET | Auth'd |
| AI | `/ai/extract-skills` | POST | Worker |
| | `/ai/transcribe` | POST (async task) | Worker |
| | `/ai/tasks/{taskId}` | GET | Owner |
| | `/ai/analyze-scoring/{assessmentId}` | POST | Assessor |
| Qualification | `/qualifications` | GET/POST | Admin (write) |
| | `/qualifications/match` | POST | Worker/Assessor |
| | `/qualifications/{id}/versions` | GET/POST | Admin |
| | `/qualifications/import` | POST | Admin |
| Assessment | `/assessments` | GET/POST | Admin/Assessor |
| | `/assessments/{id}` | GET | Participants |
| | `/assessments/{id}/assign` | POST | Admin |
| | `/assessments/{id}/schedule` | PUT | Admin/Assessor |
| | `/assessments/{id}/results` | POST/PUT | Assessor |
| | `/assessments/{id}/submit` | POST | Assessor |
| | `/assessments/{id}/reassess` | POST | Assessor/Admin |
| Evidence | `/evidence/uploads` | POST (init session) | Assessor |
| | `/evidence/uploads/{sid}/chunk/{n}` | PUT | Assessor |
| | `/evidence/uploads/{sid}/complete` | POST | Assessor |
| | `/evidence/{id}` | GET | Participants |
| | `/evidence/{id}/stream-url` | GET | Authorised (signed) |
| | `/evidence/{id}/segments` | POST | Assessor |
| | `/evidence/{id}/verify` | POST | Assessor |
| | `/evidence/{id}/access-log` | GET | Admin |
| Skill gap | `/skill-gaps/analyze/{assessmentId}` | POST | Assessor/System |
| | `/workers/{id}/skill-gaps` | GET | Auth'd |
| | `/skill-gaps/{id}/review` | POST | Assessor |
| Training | `/training/modules` | GET/POST/PUT | Admin |
| | `/training/recommendations/{workerId}` | GET | Auth'd |
| | `/training/recommendations/{id}/approve` | POST | Assessor |
| | `/training/enrolments` | POST/GET | Worker |
| | `/training/completions` | POST | Worker/Provider |
| Quality | `/assessor-quality/compare/{assessmentId}` | GET | Assessor/Admin |
| | `/assessor-quality/reviews` | POST | Assessor |
| | `/assessor-quality/analytics` | GET | Admin |
| Disputes | `/disputes` | POST/GET | Worker/Admin |
| Sync | `/sync/pull` | GET | Assessor |
| | `/sync/push` | POST | Assessor |
| | `/sync/conflicts` | GET/POST | Assessor |
| Reports | `/reports/assessment/{id}` | GET (PDF) | Participants |
| | `/reports/admin/*` | GET | Admin |
| Notifications | `/notifications` | GET/PUT | Any |
| Admin | `/admin/users`, `/admin/assessors`, `/admin/audit`, `/admin/settings`, `/admin/ai/models` | CRUD | Admin |
| Realtime | `/ws/status` or `/sse/status` | WS/SSE | Auth'd |
| Health | `/health` | GET | Public |

### Standard Response Envelope
```json
{ "success": true, "data": {}, "error": null, "traceId": "..." }
```
Errors: `400/422` validation, `401` unauthenticated, `403` forbidden, `404`, `409` sync conflict, `413` file too large, `415` unsupported media, `429` rate limited.

---

## 18. SECURITY, PRIVACY AND COMPLIANCE

### 18.1 Security
| Area | Control |
|------|---------|
| Authentication | JWT (short-lived) + refresh token rotation; OTP; MFA for admin/assessor |
| Authorisation | RBAC dependencies + resource-level checks (assessor sees only assigned candidates) |
| Passwords | Argon2/BCrypt, lockout, rate limiting |
| Transport | TLS 1.2+, HSTS |
| At rest | AES-256 for DB/storage; encrypted offline cache |
| Files | Magic-number validation, ClamAV scan, no executable uploads, random storage keys |
| Evidence access | Pre-signed, short-expiry URLs; no public buckets |
| Inputs | Pydantic validation, parameterised queries (SQLAlchemy), output encoding, CSRF/XSS/CORS hardening |
| Secrets | Environment/secret manager, never in repo |
| Workers | Celery/Redis on private network only |
| Audit | Hash-chained append-only audit log |
| Standards | OWASP Top 10 and ASVS checklist |

### 18.2 Privacy and Legal
- Follow India's **Digital Personal Data Protection Act, 2023** principles: purpose limitation, consent, minimisation, retention limits, rights to access/correction/erasure, breach reporting. Verify current requirements before production use.
- Explicit consent for photo/video/voice and GPS capture; separate consent for AI processing and research use.
- Role-based minimum necessary access to videos.
- Data retention schedule; anonymise data used for research and analytics.
- Do **not** store Aadhaar numbers unless legally authorised.

### 18.3 Responsible AI
- Human-in-the-loop for every decision; AI never certifies.
- Explainability: show matched skills, similarity, evidence.
- Bias testing across language, gender, region.
- Clearly label AI-generated content.

---

## 19. NON-FUNCTIONAL REQUIREMENTS

| Category | Requirement |
|----------|-------------|
| Performance | API p95 < 500 ms (non-AI); skill extraction < 5 s; page load < 3 s on 4G |
| Video | Upload resumes within 10 s of reconnect; 5-min 720p clip uploads reliably on 2 Mbps |
| Scalability | 1,000 concurrent users; stateless API containers; horizontal scaling; separate worker queues |
| Availability | 99.5% target; automated backups; RPO ≤ 24 h, RTO ≤ 4 h |
| Offline | Full assessment (scoring + evidence capture) with zero connectivity |
| Usability | Mobile-first; ≤ 3 taps to key actions; Tamil + English |
| Accessibility | WCAG 2.1 AA target |
| Compatibility | Chrome, Edge, Firefox, Safari; Android 8+ browsers |
| Maintainability | Layered modules, ≥ 70% test coverage on core logic, type hints + mypy, OpenAPI docs |
| Auditability | Every state change logged with actor, time, old/new value |
| Data integrity | Foreign keys, transactions, optimistic locking (`version`) |
| Observability | Metrics, structured logs with trace IDs, alerts, Celery monitoring |
| Portability | Dockerised; S3-compatible storage; no vendor lock-in |

---

## 20. UI SCREENS AND NAVIGATION

### Worker
`Registration/Consent` → `Dashboard` → `Profile` → `Experience (text/voice)` → `AI Skills Review` → `Qualification Suggestions` → `Assessment Status` → `Competency & Gap Report` → `Recommended Training` → `Training Progress` → `Reports` → `Notifications` → `Help and Support`

**Worker dashboard widgets:** profile completion, experience status, extracted skills, qualification status, assessment status, competency status, skill gaps, training recommendations, notifications.

### Assessor
`Dashboard` → `Assigned Candidates` → `Candidate Detail` → `Qualification Review` → `Schedule` → `Practical Assessment Checklist` → **`Evidence Capture (Video/Photo)`** → **`Upload Queue`** → **`Evidence Verification (Video Player + Timestamp Tags)`** → `Scoring Interface` → `AI Review Panel` → `Skill-Gap Review` → `Training Review` → `Consistency Comparison` → `Report Builder` → `History` → `Offline & Sync Centre`

### Admin
`Dashboard` → `Users` → `Assessors` → `Qualifications (QP/NOS/Criteria/Rubrics)` → `Assessment Management` → `Scheduling` → `Evidence Management` → `Training Catalogue` → `AI Monitoring` → `Gap Analytics` → `Assessor Quality` → `Reports` → `Audit Logs` → `Security and Permissions` → `System Settings`

### UX Principles
- Big buttons, icons plus text, voice prompts, minimal typing.
- Status chips on every record.
- "Why this result?" explainer linking to evidence.
- Persistent sync/connectivity banner.

---

## 21. PROJECT FOLDER STRUCTURE

```
skillbridge-ai/
├── README.md
├── AGENTS.md                     # rules for the AI coding agent (see Section 27)
├── docker-compose.yml
├── docs/                         # this file, diagrams, research notes
├── frontend/                     # React + Tailwind PWA
│   └── src/
│       ├── app/ (routes, providers)
│       ├── features/
│       │   ├── auth/  worker/  assessor/  admin/
│       │   ├── evidence/ (recorder, uploader, player, queue)
│       │   ├── offline/ (dexie db, sync engine)
│       │   └── reports/
│       ├── components/  hooks/  services/  i18n/  utils/
├── backend/                      # FastAPI
│   ├── app/
│   │   ├── main.py  core/ (config, security, deps, rbac)  db/ (session, base)
│   │   ├── modules/
│   │   │   ├── auth/ workers/ assessors/ qualifications/ assessments/
│   │   │   ├── evidence/ skillgap/ training/ quality/ sync/
│   │   │   ├── reports/ notifications/ audit/ admin/
│   │   │   └── (each: router.py, schemas.py, models.py, service.py, repository.py)
│   │   ├── ai/
│   │   │   ├── skill_extraction/  qualification_matching/  scoring_support/
│   │   │   ├── gap_detection/  recommendation/  consistency/  speech/  video_analysis/
│   │   └── workers/ (celery_app.py, media_tasks.py, ai_tasks.py, notify_tasks.py, report_tasks.py)
│   ├── alembic/ (migrations)
│   └── tests/
├── data/                         # seed qualification, rubrics, training (tailoring, ILLUSTRATIVE)
├── infra/                        # nginx, CI/CD, k8s manifests
└── tests/                        # e2e (Playwright/Cypress)
```

---

## 22. DEVELOPMENT ROADMAP (7 MONTHS)

| Month | Focus | Deliverables |
|-------|-------|-------------|
| **1** | Foundation | Study RPL/NSQF guidelines, pick tailoring, collect approved criteria, DB design, repo + CI, Docker Compose, auth + RBAC |
| **2** | Worker module | Registration, consent, profiles, experience, voice input, AI skill extraction, qualification matching |
| **3** | Assessor module | Dashboard, assignment, checklist, rubric scoring, **evidence capture and video upload (chunked)** |
| **4** | Verification + AI | Evidence verification + timestamp tags, scoring assistance, gap engine, training recommendation |
| **5** | Research + offline | Dual-assessor consistency, Kappa/ICC, PWA, IndexedDB, sync/conflicts, offline video queue |
| **6** | Testing | Pilot with trainers/assessors, usability tests, security tests, performance tests |
| **7** | Finalisation | Evaluation results, PDF reports, documentation, demo, paper/thesis writing |

### Build Phases (for implementation order)
1. Foundation (repo, auth, roles) 2. Worker module 3. Qualification mapping 4. Assessment module 5. Evidence and video 6. AI analysis 7. Research contribution (consistency) 8. Offline and reporting.

### Priority Summary
| Feature | Priority |
|---|---|
| Worker registration, experience, AI skill extraction, NSQF mapping | Essential |
| Assessor management, assignment, checklist, evidence collection and verification | Essential |
| AI-assisted scoring, skill-gap detection, bridge-course recommendation, assessment report | Essential |
| Assessor consistency analysis | Essential (research contribution) |
| Offline assessment | Essential |
| Multilingual voice input | Additional |
| AI video/image analysis | Advanced prototype |
| Full government platform integration | Only with authorised API access |

### MVP (Minimum Demo)
1. Register worker → declare skills → AI extract → confirm.
2. Match tailoring qualification.
3. Admin assigns assessor.
4. Assessor scores criteria and **uploads video evidence**, then verifies.
5. System shows gaps → recommends 2 modules.
6. Generates PDF report.
7. Two-assessor agreement metric displayed.

---

## 23. TESTING AND EVALUATION PLAN

### 23.1 Software Testing
| Type | Tools | Focus |
|------|-------|-------|
| Unit | Pytest, Vitest/Jest | Gap rules, scoring, RBAC |
| Integration | Pytest + Testcontainers (Postgres, Redis, MinIO) | API + DB + workers |
| E2E | Playwright/Cypress | Full workflow |
| Upload stress | k6/Locust | Large videos, interrupted networks |
| Offline | Browser throttling/airplane mode | Sync/conflicts |
| Security | OWASP ZAP, dependency scan (pip-audit) | Vulnerabilities |
| Accessibility | Lighthouse, axe | WCAG |
| Usability | SUS questionnaire with real users | Ease of use |

### 23.2 AI Evaluation
| Module | Metrics |
|--------|---------|
| Skill extraction | Precision, recall, F1 on labelled worker descriptions |
| Qualification matching | Top-1/Top-3 accuracy, MRR |
| Gap detection | Agreement with expert assessor labels |
| Recommendation | Precision@K, relevance rating by trainers |
| Speech recognition | Word Error Rate (Tamil/English) |
| Video quality check | Accuracy of flagged poor videos |

### 23.3 Research Evaluation
- Cohen's Kappa/ICC (baseline vs SkillBridge).
- Time to complete assessment.
- Reduction in recommended training hours.
- Assessor and worker satisfaction (SUS/Likert).
- Evidence completeness rate.

---

## 24. RISKS AND MITIGATIONS

| Risk | Impact | Mitigation |
|------|--------|-----------|
| No access to official qualification data | High | Use public NQR data; manual curation; CSV import |
| No real assessor access | High | Early outreach to vocational trainers/ITIs/SSC partners |
| Video storage cost/size | Med | Transcode, compress, retention policy, tiered storage |
| Poor rural connectivity | High | Offline-first, resumable chunked uploads |
| AI misclassification | High | Human-in-loop, confidence thresholds, explanations |
| Tamil speech accuracy | Med | Evaluate/fine-tune Whisper; allow text correction |
| Heavy AI blocking API | Med | Celery queues, separate worker containers |
| Privacy breach | High | Encryption, RBAC, signed URLs, audit, consent |
| Scope creep | High | One trade first; MVP; priority tags |
| Assessor resistance | Med | Simple UI, training, offline support |
| Legal ambiguity on certification | Med | Position as assessment support only |

---

## 25. DEMO SCRIPT AND ACCEPTANCE CRITERIA

### 25.1 Demo Script (10 minutes)
1. **Admin:** show imported tailoring qualification, rubric, training catalogue.
2. **Worker (Lakshmi):** register → speak experience in Tamil → AI skills → confirm.
3. **System:** qualification suggestion with matched NOS.
4. **Admin:** assign assessor.
5. **Assessor (offline):** switch to airplane mode, score criteria, **record video**, queue upload.
6. Reconnect → video uploads in background → processing → verify with timestamp tag.
7. **AI panel:** flags missing safety evidence; assessor adds it.
8. **Gap report:** 2 gaps; click "Why?" → opens the exact video segment.
9. **Training:** only 2 bridge modules recommended; assessor approves.
10. **Second assessor** scores independently → Kappa/ICC dashboard.
11. **Report PDF** with evidence references and approval history.

### 25.2 Acceptance Criteria
- [ ] A score cannot be submitted without a criterion mapping.
- [ ] Gap analysis ignores unverified results (shows `PENDING_VERIFICATION`).
- [ ] Video upload resumes after network interruption without restarting.
- [ ] Video hash on server equals client hash.
- [ ] Offline assessment syncs with no data loss; conflicts are surfaced, not overwritten.
- [ ] Worker cannot access other workers' data or edit assessor scores.
- [ ] Assessor sees only assigned candidates.
- [ ] Every verification/modification has an audit entry.
- [ ] Training recommendations exist only for non-demonstrated competencies.
- [ ] Report contains evidence references, approval history, and a disclaimer that SkillBridge does not issue certificates.
- [ ] Consent recorded before any video capture.
- [ ] Consistency metrics computed for ≥ 2 independent assessors.
- [ ] Declared skills are stored separately from verified competencies.
- [ ] Permissions enforced by the backend, verified by tests (not only UI hiding).

---

## 26. GLOSSARY

| Term | Meaning |
|------|---------|
| **RPL** | Recognition of Prior Learning |
| **NSQF** | National Skills Qualifications Framework |
| **NQR** | National Qualifications Register |
| **QP** | Qualification Pack |
| **NOS** | National Occupational Standard |
| **PC** | Performance Criteria |
| **Declared skill** | Skill claimed by worker, unverified |
| **Verified competency** | Skill demonstrated and verified by assessor with evidence |
| **Skill gap** | Required competency not (fully) demonstrated after verification |
| **Bridge training** | Short targeted training to close a gap |
| **Cohen's Kappa** | Agreement statistic for two raters on categories |
| **ICC** | Intraclass Correlation Coefficient for numeric rating reliability |
| **PWA** | Progressive Web App (installable, offline-capable) |
| **Evidence traceability** | Link from every result to criterion and evidence |

---

## 27. AI CODING-AGENT BUILD GUIDE (RULES AND PHASE PROMPTS)

Use this section when handing the project to an AI coding agent (e.g., Antigravity). Do not give the whole project in one prompt; work phase by phase.

### 27.1 Setup
1. Put this file at `docs/SKILLBRIDGE_AI_REQUIREMENTS.md`.
2. Create `AGENTS.md` (or the agent's rules/instructions file) with the standing rules below.
3. Commit to Git after each approved phase.

### 27.2 Standing Rules (paste into AGENTS.md / rules)
```
You are building SkillBridge AI. Source of truth: docs/SKILLBRIDGE_AI_REQUIREMENTS.md.
- Stack: React + Tailwind PWA, FastAPI, SQLAlchemy + Alembic, PostgreSQL (pgvector),
  Celery + Redis, MinIO, FFmpeg. Do not add other frameworks without asking.
- Always present a short plan first and wait for approval before large changes.
- Work on ONE phase at a time. Do not build later-phase features.
- Follow the Golden Business Rules (Section 5): declared != verified, gaps only from verified
  results, AI never certifies, no silent overwrite on sync, backend-enforced permissions.
- Every phase must include: migrations, tests, README updates, run instructions.
- Use seed data for ONE trade (tailoring). Never invent official qualification codes;
  mark all sample data as ILLUSTRATIVE.
- Use type hints, Pydantic schemas, and keep module structure from Section 21.
- After each phase: run tests, report pass/fail, then stop.
```

### 27.3 Master Prompt (send first)
```
Read docs/SKILLBRIDGE_AI_REQUIREMENTS.md fully. Do not write code yet.
1. Summarise the project in 10 lines.
2. List ambiguities or missing decisions.
3. Propose the repository structure and phase-by-phase plan.
4. Wait for my approval.
```

### 27.4 Phase Prompts
| Phase | Ask for |
|---|---|
| 1. Foundation | Repo scaffold, Docker Compose (Postgres+pgvector, Redis, MinIO), FastAPI app, Alembic, JWT auth with Worker/Assessor/Admin RBAC, React + Tailwind shell with role-based routing, CI |
| 2. Worker | Registration + OTP, consent, profile, experience (text/voice), skills table with DECLARED/CONFIRMED, worker dashboard |
| 3. Qualification | Qualification/QP/NOS/criteria/rubric tables with versioning; admin CSV/JSON import; tailoring seed; embedding generation; matching endpoint |
| 4. Assessment | Admin assignment/scheduling, assessor dashboard, checklist, criterion-wise scoring, draft/submit, audit log |
| 5. Evidence and video | Upload sessions, chunked resumable upload, hash check, Celery media worker (scan, transcode, thumbnails), verification workflow, timestamp tags, signed URLs, access log, completeness meter |
| 6. AI | Skill extraction, speech-to-text, scoring-support flags, gap detection rules, training recommender, "Why?" explanations |
| 7. Consistency | Blinded second-assessor scoring, disagreement view, Kappa/ICC computation and dashboard |
| 8. Offline and reports | PWA, Dexie offline store, offline video queue, sync with conflict handling, PDF report, admin analytics, notifications |
| 9. Extras and hardening | Priority extra features (Section 15), security review, performance tests, documentation, demo data |

Phase prompt template:
```
Implement Phase N: <name> from the spec (sections X, Y).
First show your plan and the files you will create. After I approve:
build it, write tests for the business rules, run them, and show how to run and verify
manually. Do not start Phase N+1.
```

### 27.5 Tips
- Test each phase yourself; try to break the business rules.
- Correct drift narrowly: "You used X, spec says Y. Fix only that."
- Split hard phases (video upload, offline sync, gap engine) into 2–3 smaller requests.
- Provide real tailoring criteria and sample worker descriptions for testing.
- Ask the agent to explain key modules so you can defend them in your viva.
- Never put secrets in prompts or Git.

---

### Final Positioning Statement
> **SkillBridge AI** is a connected, evidence-based RPL system, not just three dashboards. Its three differentiators are **(1) Evidence-to-Competency Traceability with video proof**, **(2) Assessor Consistency Analysis**, and **(3) Verified Skill-Gap Detection with targeted bridge training**, built on a unified Python backend and designed offline-first for real-world assessment conditions.
