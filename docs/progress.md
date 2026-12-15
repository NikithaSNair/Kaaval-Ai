# KAAVAL AI — Implementation Progress & Roadmap

This document tracks implemented milestones, current system architecture, deferred capabilities, and upcoming frontend work.

---

## 1. Completed Backend Phases

### Stage B — Authentication, Case RBAC, Ingestion & Custody
- **B1 — Auth & Roles:** `User` table (`argon2-cffi` Argon2id hashes, `admin`/`investigator`/`viewer` roles, active status), JWT login (`POST /api/v1/auth/login`), role dependencies, CLI admin creation script ([backend/scripts/create_admin.py](../backend/scripts/create_admin.py)), and initial migrations.
- **B2 — Cases & Membership:** `CaseCreate` / `CaseRead` schemas, `Case.data_class` (`synthetic`/`real`/`unknown`), timezone & analysis `settings`, `CaseMember` isolation, auto-generated `KAAVAL-YYYY-NNN` case numbers, and `GET /api/v1/cases/{id}`.
- **B3 — Streaming Hashed Upload:** `POST /api/v1/cases/{case_id}/evidence` with 64 KiB streaming SHA-256 hashing, `MAX_UPLOAD_MB` enforcement, per-case deduplication, `0444` blob storage, and client-filename isolation.
- **B4 — Chain of Custody & Audit:** Append-only `CustodyEvent` hash chain + `AuditLog`, `append_custody()` / `audit()`, and `GET /api/v1/evidence/{id}/custody` + `/verify`.
- **B5 — File Signature Validation & Safe ZIP:** Signature detection via `filetype` + UTF-8 plain text validation (`txt`, `jpg`, `png`, `pdf`, `wav`, `mp3`, `m4a`, `ogg`, `zip`), rejecting unsupported formats with `4xx` + audit, and `safe_unzip` guards (depth `<= 2`, count `<= 200`, uncompressed size `<= 200 MB`, compression-ratio, traversal, and symlink checks).

### Stage C & Audio ASR — Background Worker & Extractors
- **C1 — Job Queue & Worker:** `Job` table, `enqueue()` / `claim_ready()` (`SELECT ... FOR UPDATE SKIP LOCKED` on PostgreSQL), `MAX_ATTEMPTS = 3` retry loop in [backend/app/worker.py](../backend/app/worker.py), `POST /api/v1/cases/{id}/analyze`, `GET /api/v1/cases/{id}/jobs`, and Docker Compose `worker` service.
- **C2 — WhatsApp Parser:** Android WhatsApp `.txt` parser (`dd/mm` vs `mm/dd`, 24h & 12h AM/PM, UTC normalization, multi-line & system message handling) wired into `EXTRACT`.
- **Audio ASR & Failure Statuses:** CPU `faster-whisper` transcription (`AUDIO_EXTENSIONS`), `audioMaxSec` enforcement (`needs_split_or_reject`), `transcript_segment` `Artifact` records (`tStart`, `tEnd`, `avg_logprob`, `asr_low_conf`), and failure status mapping surfaced in `GET /cases/{id}/jobs`.

### Authentication Security Hardening & Bootstrap
- CLI-only initial admin bootstrap (`scripts/create_admin.py` without `--password` flag), development-gated demo officer seeding (`scripts/seed_demo_officer.py` gated on `APP_ENV=development` and `ALLOW_DEMO_AUTH=true`), pending TOTP enrollment enforcement (`mfa_enabled=False` until first OTP verification), strict JWT claim validation, one-time MFA challenge consumption, dual login/MFA rate limiting, and [docs/dev.md](dev.md).

### Phase 1 & 1.1 — Reliability & Concurrency Hardening
- Unique `(evidence_id, seq)` constraint ([0400cc221986_add_custody_event_unique_seq.py](../backend/migrations/versions/0400cc221986_add_custody_event_unique_seq.py)) with PostgreSQL row locking and safe transaction rollback/retry rules in `custody.py`.
- PostgreSQL advisory transaction lock (`pg_advisory_xact_lock`) and scoped uniqueness retry handling for case-number allocation in `cases.py`.
- Strict job/evidence case checks and terminal extraction failure handling (`missing_evidence`, `invalid_evidence`, `missing_evidence_file`) in `worker.py`, plus isolated PostgreSQL concurrency integration tests.

### Phase 2 & 2.1 — Scalable Results API & Normalized Provenance
- Case-scoped Results endpoints (`GET /cases/{id}/messages`, `/messages/{id}`, `/entities`, `/entities/{id}`) with search, filters, bounded pagination, and allowlisted `raw_metadata`.
- Normalized `EntityMessage` join table, backfill migration ([fa9ae102da77_add_entity_messages_and_results_indexes.py](../backend/migrations/versions/fa9ae102da77_add_entity_messages_and_results_indexes.py)), SQL-level `evidence_id` entity filtering, `ROW_NUMBER()` capped provenance (`50` messages), chunked `IN` queries (`<= 500`), and stale-link cleanup during WhatsApp re-extraction.

### Phase 3.1 — Intelligence Engine, Snapshots, Findings, Review & Timeline APIs
- **Phase 3.1A (Schema Foundation):** Extended `Indicator` (`detection_strength`, `strength_band`, `evidence_completeness`, `priority_overridden`, `dedup_key`, `evidence_stale`, `evidence_snapshot`, `supersedes_indicator_id`), `IndicatorMessage`, append-only `FindingReview`, and deterministic `TimelineEvent` identity via reversible migration [4a55d097a1bf_add_phase3_intelligence_schema.py](../backend/migrations/versions/4a55d097a1bf_add_phase3_intelligence_schema.py).
- **Phase 3.1B (Immutable Snapshots):** Write-once per-evidence snapshots (`by_evidence[evidence_file_id]` + legacy top-level preservation), `evidence_stale` marking, and per-evidence `FINDING_EVIDENCE_STALE` auditing prior to cascading message replacement on WhatsApp re-extraction.
- **Phase 3.1 Step 3 (Intelligence Engine & Worker):** Offline deterministic 7-category rule engine (`rules-v1`) covering `secrecy_request`, `intimate_photo_request`, `platform_migration`, `emotional_manipulation`, `isolation_attempt`, `threats_coercion`, and `personal_info_location` with contextual suppression, English + Malayalam/Manglish patterns, single-evidence windowing (`windowN=10`, `windowStep=5`), heuristic scoring, conservative priority assignment, timeline synchronization, and per-evidence atomic commits inside `ANALYZE_CASE`.
- **Phase 3.1 Step 4 & Hardening (Findings, Review & Timeline APIs):** Case-scoped `GET /cases/{id}/findings`, `GET /cases/{id}/findings/{finding_id}`, `POST /cases/{id}/findings/{finding_id}/review` (state machine + notes/override validation + `FOR UPDATE` + conditional `UPDATE` + append-only `FindingReview` + `AuditLog`), `GET /cases/{id}/timeline`, merged live/snapshot provenance hydration, and dialect-native PostgreSQL JSONB / SQLite JSON1 `evidence_id` snapshot filtering.

---

## 2. Completed Frontend Phases

- **Stage I1–I2 (Auth, Cases & Evidence UI):** Next.js 15 App Router scaffold, two-column `/login` portal (email/Officer ID + password + TOTP MFA), JWT storage & `api()` bearer wrapper, `/cases` list/creation (`DataClassBadge`), and `/cases/[id]` case overview (job statuses, XHR drag-and-drop upload, SHA-256 copy, custody timeline & verify).
- **Phase 3.2A (Architecture Assessment):** End-to-end backend/frontend contract mapping and workspace design.
- **Phase 3.2B Task 1 (Core Types, Investigation API Client & AppShell Hardening):**
  - Phase 3.1 TypeScript models matching exact backend casing ([frontend/src/lib/types.ts](../frontend/src/lib/types.ts)).
  - Query-builder & error-classified API client ([frontend/src/lib/investigationApi.ts](../frontend/src/lib/investigationApi.ts)) with unit tests ([frontend/src/lib/investigationApi.test.ts](../frontend/src/lib/investigationApi.test.ts)).
  - Hardened `AppShell` session verification with `Retry` / `Sign out` recovery and `AuthContext` (`useCurrentUser`), plus `PriorityBadge`, `ReviewStatusBadge`, `CategoryBadge`, `StrengthBadge`, and `StaleEvidenceBadge` in [frontend/src/components/Badges.tsx](../frontend/src/components/Badges.tsx).

---

## 3. Current Architecture & Capabilities Summary

- **Auth & Isolation:** JWT + TOTP MFA; all investigation routes enforce `CaseMember` membership (`403` for non-members including non-member admins; `404` on cross-case finding IDs; viewer role enforced read-only).
- **Extraction vs. Intelligence Boundary:**
  - WhatsApp `.txt` -> `Message` -> `Entity` / `EntityMessage` -> `Indicator` / `IndicatorMessage` / `TimelineEvent`.
  - Audio (`wav`/`mp3`/`m4a`/`ogg`) -> `faster-whisper` -> `transcript_segment` `Artifact` rows (not yet wired into intelligence analysis).
- **Verified Automated Tests:** 91 SQLite backend tests, 7 isolated PostgreSQL 16 integration tests, and 5 frontend unit tests + Next.js production build.

---

## 4. Deferred Work

- **Additional Extractors & Media Intelligence:** Image OCR extraction (`ocrLangs` case setting reserved), PDF text extraction, and adapter/projection from `transcript_segment` audio artifacts into behavioral intelligence.
- **Advanced Intelligence & Correlation:** Remaining deferred indicator categories (e.g., age questioning, sexualized conversation, boundary testing, gifts/rewards, repeated escalation patterns), cross-evidence behavioral correlation within a case, and optional local ML/LLM assistance (`ALLOW_EXTERNAL_LLM=false`).
- **Reporting & Admin Workflows:** Full implementations of `REANALYZE_LEAD` and `BUILD_REPORT` worker handlers, PDF investigation report export, case member management endpoints/UI, and audit log filtering UI.
- **Session Lifecycle Improvements:** Per-case `my_role` exposure on `CaseRead`, server-side JWT `jti` revocation on `/auth/logout`, and JWT refresh/sliding sessions if needed.

---

## 5. Next Planned Frontend Work

### Phase 3.2B Task 2 — Tabbed Case Workspace & Findings / Review UI
- Extract existing `/cases/[id]` sections into an Overview & Custody tab (`OverviewSection`) without regressing upload/custody behavior.
- Add `FindingsWorkspace` (desktop master-detail split):
  - Filterable, paginated Findings list (`indicator_type`, `priority`, `review_status`, `evidence_id`, `evidence_stale`).
  - `FindingDetailPanel` displaying heuristic score breakdown (explicitly uncalibrated), `evidence_stale` warning, merged live + per-evidence snapshot provenance, linked evidence/timeline references, and jump-to-Message / jump-to-Timeline actions.
  - Role-aware `FindingReviewPanel` enforcing allowed transitions, mandatory notes on rejection or priority override, optimistic concurrency (`expected_status`, `expected_updated_at`) with `409` reload recovery, read-only viewer presentation, and append-only `review_history`.

### Phase 3.2B Task 3 — Timeline, Messages & Entities Workspaces
- Implement `TimelineWorkspace` (`GET /cases/{id}/timeline` with evidence, event type, and date filters + finding deep-linking).
- Implement `MessagesWorkspace` (`GET /cases/{id}/messages` with search, sender, evidence, date filters, line-range provenance, and message-jump highlight) and `EntitiesWorkspace` (`GET /cases/{id}/entities` with bounded provenance and `EntityLink` display).
- Verify with `npm run typecheck`, `npm run build`, unit tests, and end-to-end investigator/viewer flows.
