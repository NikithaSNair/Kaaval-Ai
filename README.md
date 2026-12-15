# KAAVAL AI

**AI-Assisted Cyber Investigation, Digital Evidence Management & Online Grooming Detection Assistant**

> **Prototype / Academic Project Notice:** KAAVAL AI is an investigative decision-support prototype intended for demonstration and academic research. It is **not** officially developed, approved, endorsed, or deployed by Kerala Police. It does **not** determine guilt or replace forensic/legal judgment; all findings are advisory signals requiring human investigator review.

---

## Implemented Capabilities

### 1. Backend Platform, Authentication & Case-Level RBAC
- **API & Storage:** FastAPI service backed by PostgreSQL 16 (with SQLModel and Alembic migrations) and SQLite support for isolated unit/integration tests.
- **Authentication & MFA:** Argon2id password verification (`argon2-cffi`), short-lived JWT access tokens (`sub`, `typ`, `jti`, `iat`, `exp` claim checks + in-memory single-process revocation), TOTP MFA (`pyotp`) with one-time challenge consumption and mandatory pending-enrollment flow for administrators, plus single-process rate limiting.
- **Provisioning:** CLI-only initial administrator bootstrap ([backend/scripts/create_admin.py](backend/scripts/create_admin.py)) and strictly development-gated demo officer seeding ([backend/scripts/seed_demo_officer.py](backend/scripts/seed_demo_officer.py), disabled unless `APP_ENV=development` and `ALLOW_DEMO_AUTH=true`).
- **Role-Based & Case-Scoped Access Control:** Global user roles (`admin`, `investigator`, `viewer`) paired with per-case `CaseMember` membership enforcement (`require_case_member`, investigator/admin write gates, and non-member admin isolation). Auto-generated case numbers (`KAAVAL-YYYY-NNN`), data classification (`synthetic`/`real`/`unknown`), timezone (`Asia/Kolkata` default), and per-case analysis settings.

### 2. Evidence Ingestion & Chain of Custody
- **Validated Streaming Upload:** `POST /api/v1/cases/{case_id}/evidence` streams uploads in 64 KiB chunks while computing SHA-256 digests, enforces `MAX_UPLOAD_MB`, deduplicates blobs per `(case_id, sha256_hash)`, ignores client filenames on disk, and writes evidence read-only (`0444`).
- **Magic-Signature Type Detection & Safe ZIP:** Validates file headers via `filetype` / strict UTF-8 text checks (allowing `txt`, `jpg`, `png`, `pdf`, `wav`, `mp3`, `m4a`, `ogg`, `zip`) and unpacks `.zip` archives with depth (`<= 2`), file-count (`<= 200`), total-size (`<= 200 MB`), compression-ratio, symlink, and path-traversal guards.
- **Hash-Chained Custody & Audit Trail:** Append-only `CustodyEvent` ledger protected by sequence uniqueness (`(evidence_id, seq)`) and PostgreSQL `FOR UPDATE` row serialization, `GET /api/v1/evidence/{id}/custody` and `/verify` hash-chain verification endpoints, and structured `AuditLog` recording.

### 3. Background Processing, WhatsApp Extraction & Audio Transcription
- **Job Queue & Worker:** Database-backed `Job` queue (`queued`/`running`/`done`/`retry`/`failed`, `MAX_ATTEMPTS = 3`) using PostgreSQL `SELECT ... FOR UPDATE SKIP LOCKED` in [backend/app/worker.py](backend/app/worker.py) and `POST /api/v1/cases/{id}/analyze` / `GET /api/v1/cases/{id}/jobs`.
- **WhatsApp Text Extraction (`EXTRACT`):** Parses Android `.txt` exports (24h and 12h AM/PM), respects case `dateOrder` (`dd/mm` vs `mm/dd`) and `tz` (converted to UTC), preserves multi-line messages and `is_system` flags, and populates `Message` rows.
- **Audio Transcription (`EXTRACT`):** Runs local CPU `faster-whisper` (`ASR_MODEL_SIZE`, default `base`) on `wav`, `mp3`, `m4a`, and `ogg` evidence files within `audioMaxSec`, saving `transcript_segment` `Artifact` records (`tStart`, `tEnd`, `avg_logprob`) and surfacing failure/confidence statuses (`asr_low_conf`, `needs_split_or_reject`, `parse_failed`). **Note:** Audio `transcript_segment` artifacts are stored separately from `Message` rows and are not yet fed into the message intelligence pipeline.

### 4. Rule-Based Intelligence Engine, Snapshots & Investigation APIs
- **Entity Extraction & Results API:** Deterministic extraction of emails, phones, URLs, and handles into normalized `(Entity, EntityMessage)` tables, exposed via paginated, case-scoped `GET /api/v1/cases/{id}/messages` and `GET /api/v1/cases/{id}/entities` endpoints with bounded provenance (`50`-item sampling).
- **Seven-Category Behavioral Intelligence Engine (`rules-v1`):** Offline, deterministic contextual rule engine ([backend/app/services/intelligence.py](backend/app/services/intelligence.py)) operating per `evidence_file_id` over sliding conversation windows (`windowN=10`, `windowStep=5`) with English and starter Malayalam/Manglish Unicode & transliteration rules across exactly seven categories:
  - `secrecy_request`
  - `intimate_photo_request`
  - `platform_migration`
  - `emotional_manipulation`
  - `isolation_attempt`
  - `threats_coercion`
  - `personal_info_location`
- **Uncalibrated Heuristic Strength & Conservative Priority:** Computes heuristic `detection_strength`, `strength_band` (`low`/`moderate`/`strong`), independent `evidence_completeness`, conservative `PriorityLevel` (`LOW`/`MEDIUM`/`HIGH`/`CRITICAL`), and deterministic `TimelineEvent` synchronization while preserving prior investigator review decisions and priority overrides.
- **Immutable Re-Extraction Snapshots:** Before WhatsApp re-extraction deletes/replaces old `Message` rows, `_preserve_reviewed_indicator_snapshots()` freezes write-once per-evidence snapshots (`by_evidence[evidence_file_id]`) on reviewed `Indicator` records, marks `evidence_stale=True`, and records `FINDING_EVIDENCE_STALE` audit events.
- **Findings, Review & Timeline APIs:**
  - `GET /api/v1/cases/{id}/findings` & `GET /api/v1/cases/{id}/findings/{finding_id}` (filters by category, priority, review status, stale state, and dialect-native PostgreSQL JSONB / SQLite JSON1 `evidence_id` snapshot matching; merges live and frozen snapshot provenance).
  - `POST /api/v1/cases/{id}/findings/{finding_id}/review` (role-gated state machine `pending -> accepted|rejected|needs_review`, `needs_review -> accepted|rejected`, mandatory notes on rejection or priority override, PostgreSQL `FOR UPDATE` + conditional `UPDATE`, append-only `FindingReview` history, and `FINDING_REVIEW` audit log).
  - `GET /api/v1/cases/{id}/timeline` (chronological retrieval with event type, evidence, and date-range filters).

### 5. Frontend (`Next.js 15`, `React 19`, `TypeScript`, `Tailwind CSS v4`)
- Implemented routes:
  - `/` (`src/app/page.tsx`): Token validity redirect to `/cases` or `/login`.
  - `/login` (`src/app/login/page.tsx`): Two-column portal supporting email/Officer ID + password + 6-digit TOTP MFA verification.
  - `/cases` (`src/app/cases/page.tsx`): Assigned case listing with `DataClassBadge` and role-gated case creation.
  - `/cases/[id]` (`src/app/cases/[id]/page.tsx`): Case overview with job queue statuses, drag-and-drop evidence upload with XHR progress, SHA-256 display, custody timeline inspection, and chain verification.
- Completed Phase 3.2B Task 1 foundation: Phase 3.1 TypeScript contracts ([frontend/src/lib/types.ts](frontend/src/lib/types.ts)), query-validated investigation API client ([frontend/src/lib/investigationApi.ts](frontend/src/lib/investigationApi.ts)), hardened session recovery in `AppShell` ([frontend/src/components/AppShell.tsx](frontend/src/components/AppShell.tsx)), and finding/review badges ([frontend/src/components/Badges.tsx](frontend/src/components/Badges.tsx)).

---

## Planned & Deferred Capabilities

Features below are **not** currently implemented in the running application:
- **In-progress / Next Frontend Milestone (`Phase 3.2B Tasks 2–3`):** Tabbed investigation workspace under `/cases/[id]` rendering the Findings list & filters, Finding Detail + provenance/snapshot viewer, Investigator Review workflow, Timeline explorer, and Messages/Entities views.
- **Deferred Extraction & AI Capabilities:** Image OCR extraction, PDF text extraction, integrating audio `transcript_segment` artifacts into behavioral intelligence, cross-evidence behavioral correlation, external LLM/RAG Q&A (`ALLOW_EXTERNAL_LLM` stays `false` by default), and ML model fine-tuning (`DeBERTa` / `MuRIL`).
- **Worker & Reporting Stubs:** `REANALYZE_LEAD` and `BUILD_REPORT` in [backend/app/worker.py](backend/app/worker.py) are currently stub handlers; PDF report generation and admin case-member/audit-log management UIs are deferred.

---

## Project Structure

```text
Kaaval-Ai/
├── backend/
│   ├── app/
│   │   ├── api/routes/          # auth, cases, upload/custody, results, intelligence
│   │   ├── core/                # config, database engine, Argon2id/JWT/TOTP security
│   │   ├── models/              # SQLModel tables (User, Case, EvidenceFile, CustodyEvent, Message, Entity, Indicator, FindingReview, TimelineEvent, AuditLog, Job, Artifact)
│   │   ├── services/            # ingest, filetypes, custody, jobs, analysis, intelligence, extract/{whatsapp,audio}
│   │   ├── main.py              # FastAPI app mounting /api/v1 routers
│   │   └── worker.py            # SKIP LOCKED background worker loop & job handlers
│   ├── migrations/versions/     # Alembic revision chain (head: 4a55d097a1bf)
│   ├── scripts/                 # create_admin.py, seed_demo_officer.py
│   ├── tests/                   # SQLite unit/API/migration tests + isolated PostgreSQL integration suite
│   ├── .env.example
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── app/                 # Next.js App Router (/, /login, /cases, /cases/[id])
│   │   ├── components/          # AppShell, Badges, OtpInput, branding SVGs
│   │   └── lib/                 # api, auth, authService, authValidation, investigationApi, types
│   ├── .env.example
│   └── package.json
├── docs/
│   ├── dev.md                   # Local setup, Docker, Alembic & officer bootstrap guide
│   └── progress.md              # Phase-by-phase implementation & roadmap tracker
└── docker-compose.yml           # PostgreSQL 16 (db), FastAPI (api), and worker services
```

---

## Quickstart & Configuration

1. **Environment files:**
   - Backend / Docker Compose root environment: copy [backend/.env.example](backend/.env.example) to `.env` at the repository root and replace placeholder database/JWT secrets (keep `APP_ENV=production` and `ALLOW_DEMO_AUTH=false` outside local development).
   - Frontend environment: copy [frontend/.env.example](frontend/.env.example) to `frontend/.env.local` (sets `NEXT_PUBLIC_API_URL`).
2. **Database, Migrations & Officer Bootstrap:** Follow [docs/dev.md](docs/dev.md) for starting PostgreSQL + API + worker with Docker Compose, running `alembic upgrade head`, bootstrapping the initial admin via CLI, and (optionally in local dev) seeding the demo officer.
3. **Frontend Dev Server & Verification:**
   ```bash
   cd frontend
   npm install
   npm run typecheck
   npm run dev
   ```
4. **Backend Tests:**
   - SQLite test suite (does not touch PostgreSQL):
     ```bash
     cd backend
     .venv/bin/python -m pytest tests/ --ignore=tests/test_postgres_integration.py -v
     ```
   - Isolated PostgreSQL integration suite (set `TEST_POSTGRES_URL` to a dedicated **empty** test database; never point tests at your development database):
     ```bash
     cd backend
     TEST_POSTGRES_URL="postgresql+psycopg2://..." .venv/bin/python -m pytest tests/test_postgres_integration.py -v
     ```

---

## Governance & Safety Notes

- **Advisory Decision Support Only:** Heuristic detection strengths are uncalibrated rule scores, not probabilities or proof of guilt.
- **Evidence Integrity:** Uploaded blobs are read-only (`0444`) and hash-verified via SHA-256; custody and investigator review records are append-only; reviewed findings preserve immutable per-evidence snapshots across re-extraction.
- **License:** See [LICENSE](LICENSE).
