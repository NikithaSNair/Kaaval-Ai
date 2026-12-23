# KAAVAL-AI — ML Dataset Readiness & Annotation Completion Audit

**Audit Date:** 2026-12-23  
**Repository:** `NikithaSNair/Kaaval-Ai` (`/home/nikitha-santhosh/Kaaval-Ai`)  
**Auditor Role:** ML Lead Audit (`D2` / `D3` / `D4` / `D5`)  
**Scope:** Strictly read-only audit of ML datasets, schemas, PR #7, PR #8, D5 training readiness, and minimal isolated offline annotation workflow additions in `ml/data/annotate.py` (+ `ml/tests/test_annotate.py`). Zero backend/frontend/DB edits, zero PR merges, zero fabricated labels, and zero model training executed.

---

## A. Current Repository and Branch Status

- **Checked-out branch:** `pr-3-test` at commit `0209a63` (*"Fix entity extraction retry behavior"*, also tagged `backup/pr-3-before-sync`).
- **Sync state relative to `origin/main`:** `pr-3-test` is behind `origin/main` (`2d09d97`, which includes merged **PR #2** `82da208` and **PR #3** `2d09d97`). Local `main` (`d126863`) is **32 commits behind** `origin/main`.
- **Uncommitted local workspace state on `pr-3-test`:**
  - Pre-existing modified files: `.gitignore` (ignores `/ml/.venv/`, `/models/`, `/ml/results/`), `ml/train/stage_train.py`, `ml/tests/test_stage_train.py` (adds CLI overrides, `warmup_ratio` compatibility, deferred `torch`/`transformers` import).
  - Pre-existing untracked files: `ml/data/annotation_workflow.md`, `ml/data/pilot/` (gitignored local pilot directory), `backend/scripts/data/validate_dataset.py`, `backend/tests/test_validator.py`, `backups/acpia-before-entity-migrations.dump` (0 bytes).
  - Minimal annotation-tooling changes made during this audit: `ml/data/annotate.py` and `ml/tests/test_annotate.py` (additive offline assignment, blinded adjudication CSV, `AdjudicationRecord` conversion, and D2 gold export CLI helpers).
- **Authoritative files:**
  - D2 contract & tooling: `ml/data/schemas.py`, `ml/data/config.json`, `ml/data/validate.py`, `ml/data/split.py`, `ml/data/leakage.py`, `ml/data/kappa.py`, `ml/data/export.py`, `ml/data/audit.py`, `ml/data/annotate.py`, `docs/annotation_guidelines.md`, `ml/data/authoring_template.md`, `ml/data/pilot_plan.md`, `ml/data/annotation_workflow.md`.
  - Merged on `origin/main` (not yet checked out on `pr-3-test`): `ml/data/english_adapter.py`, `ml/data/pilot_assignments_english.json`, `data/synthetic/english/*`, `reports/validation/english/*`.
  - D3/D4/D5 pipelines: `ml/eval/metrics.py`, `ml/eval/results.py`, `ml/train/baselines.py`, `ml/configs/lid.yaml`, `ml/train/lid_train.py`, `ml/notebooks/lid_kaggle.py`, `ml/configs/stage.yaml`, `ml/train/stage_train.py`.
- **Open / Merged ML PRs:**
  - **PR #1** (`adityaml03:main`): **OPEN** (*Add English Dataset Validation Pipeline*, superseded in part by PR #2).
  - **PR #2** (`adityaml03:feature/english-dataset-validation`): **MERGED** into `origin/main` (`82da208`).
  - **PR #7** (`Anjumie:feature/manglish-dataset`): **OPEN** (*data: add synthetic Manglish v1 dataset*).
  - **PR #8** (`AparnaSS07` / `feature/d4-lid-manglish-resources`): **OPEN** (*feat(ml-d4): add LID mapping, validation, neutral Manglish lexicon, fixtures, tests, and readiness report*).

---

## B. Completed ML Engineering Components

- **D2 Data Contract & Integrity (`ml/data/`):** Pydantic v2 strict models (`extra="forbid"`, UTF-8 `dataset_text_sha256` & `original_evidence_sha256`), policy validator (`validate.py`), Union-Find `template_family` / `effective_root_id` 70/15/15 splitter (`split.py`), cross-partition exact/near-duplicate leakage detector (`leakage.py`), Cohen's kappa & Krippendorff's nominal alpha (`kappa.py`), fail-closed Linux atomic gold export (`export.py`), dataset directory & packet auditor (`audit.py`), and offline spreadsheet workflow (`annotate.py`).
- **D3 Evaluation & Baselines (`ml/eval/`, `ml/train/baselines.py`):** Per-dimension P/R/F1, Macro-F1, step-wise PR-AUC, ECE, explicit `is_hard_negative` FPR, cluster percentile bootstrap CIs, privacy-safe `EvaluationResultArtifact` serializer, `LexiconBaseline`, and pure-NumPy `TfidfLogisticBaseline`.
- **D4 Token LID (`ml/configs/lid.yaml`, `ml/train/lid_train.py`, `ml/notebooks/lid_kaggle.py`):** 5-class token schema (`EN`, `MANGLISH`, `ML_SCRIPT`, `OTHER`, `PUNCT`), sub-token alignment (`first_subtoken_only`), `CharNgramNaiveBayesLID` baseline, and Kaggle MuRIL training wrapper.
- **D5 Stage Classifier (`ml/configs/stage.yaml`, `ml/train/stage_train.py`):** Masked multi-label `BCEWithLogitsLoss` (`unknown`/`not_applicable` masked), MuRIL primary (`google/muril-base-cased`) and XLM-R comparison (`FacebookAI/xlm-roberta-base`), dev-only threshold tuning, subgroup reporting by `MessageLanguageMetadata` & unseen `template_family`, and privacy-safe `model_card.md` generation.
- **Automated Verification Observed:** `PYTHONPATH=. ml/.venv/bin/python -m pytest ml/tests ml/eval -q` passed (**124 passed in 1.3s**); `python -m ml.data.audit --dataset-dir ml/data/pilot/batch_01 --require-manifest` passed (**0 errors, 0 warnings**); `stage_train --validate-only` and `lid_train --validate-only` both succeeded. *(Note: these are unit/mocked/config checks; no real model training or full-scale gold evaluation has run.)*

---

## C. Actual Dataset Counts and Annotation Status

### Summary Across All Located Sources

| Source | Location / State | Conversations | Messages (Non-System) | Structurally Valid (D2 `ConversationRecord`) | Pending Annotation | Fully Annotated | Awaiting Review / Adjudication | Gold Exported |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **Local Pilot (`batch_01`)** | `ml/data/pilot/batch_01/` (`pr-3-test`, gitignored) | 5 | 51 (49 non-system: 27 target, 22 non-target, 2 system) | **5** (`audit.py` PASS) | **5** (245/245 CSV label cells blank) | 0 | 0 | 0 |
| **English Sample + Negatives (PR #2)** | `origin/main:data/synthetic/english/` | 120 (10 + 110) | 754 (76 + 678) | **0** (120 valid pre-adapter JSONL; 0 converted to D2) | **120** (754/754 `PENDING`, `stage_labels=[]`) | 0 | 0 | 0 |
| **Manglish v1 (PR #7)** | Open PR #7 `data/synthetic/manglish/` | 100 | 685 | **0** (12/17 custom checks pass, 5 fail; 0 in D2 schema) | **100** (685/685 `PENDING`, `stage_labels=[]`) | 0 | 0 | 0 |
| **Total Authoring Pool** | Combined across branches/PRs | **225** | **1,490** (1,488 non-system) | **5 D2** (+220 pre-adapter JSONL) | **225** | **0** | **0** | **0** |

### Exact Pilot Breakdown (`ml/data/pilot/batch_01/`)
- **5 of 20 planned pilot conversations** exist (`pilot-conv-001` .. `pilot-conv-005`), covering `5` distinct `template_family` IDs (`pilot-fam-01` .. `pilot-fam-05`), `target_actor_id = "actor_a"` on all 5, and `2` system messages (`m-001` in `pilot-conv-001` and `pilot-conv-005`).
- Language distribution: `MANGLISH: 2`, `MIXED_EN_ML: 2`, `ML_SCRIPT: 1`, `EN: 0`.
- Scenarios covered so far: `trust` (2), `isolation` (1), benign hard negatives (2). Missing from the 20-conversation plan (`pilot_plan.md`): `15` conversations (`secrecy`, `coercion`, overlapping multi-dimension strategies, `4` `unknown` policy cases, `6` more hard negatives, and `1` non-explicit `sexualization` case which is **blocked pending written approval**).
- `batch_01_annotation_template.csv` has **245 rows** (`49` non-system messages × `5` dimensions) with **0 filled labels**. Zero `AnnotatorSubmission`, `AdjudicationRecord`, or `ExpertReviewRecord` JSONs exist.

---

## D. D2 Schema Compliance Findings

1. **`target_actor_id` assignments:**
   - Local `batch_01`: explicit `actor_a` on all 5 conversations.
   - `origin/main` English (`pilot_assignments_english.json` + `d2_conversion_report.md`): `0 / 120` have confirmed `target_actor_id` (`10` in `aditya_english_sample.jsonl` and `110` in `kaaval_ai_english_negatives_v1.jsonl` are `pending_confirmation`, so `english_adapter.py` properly withheld D2 conversion).
   - PR #7 Manglish: `0 / 100` declare `target_actor_id` (uses `PERSON_A`–`PERSON_D` without designating a target actor).
2. **`template_family` metadata:** Present on all 5 `batch_01` conversations (`pilot-fam-01`..`05`). Absent on all `120` English and `100` Manglish JSONL conversations (`scenario_type` exists instead, and `template_family` is not populated).
3. **Unique IDs & required message fields:** All 5 `batch_01`, 120 English, and 100 Manglish files have unique conversation and message IDs. However, the external JSONL format (`speaker`, `original_text`, `timestamp_offset_minutes`, `stage_labels`, `evidence_spans`, `review_status`) does **not** match D2 `StrictModel` (`extra="forbid"`) without running an adapter (and PR #7 currently has no D2 adapter).
4. **Language metadata (`EN`, `MANGLISH`, `ML_SCRIPT`, `MIXED_EN_ML`):**
   - `batch_01` records `language_style` in `authoring_metadata`, matching D5 subgroup tags.
   - English JSONL uses `"ENGLISH"` (mapped to `"EN"` by `english_adapter.py`).
   - PR #7 uses `"MANGLISH"`, `"MIXED"`, `"ENGLISH"`, `"MALAYALAM_SCRIPT"`, `"OTHER"` (needs mapping to `MANGLISH` / `MIXED_EN_ML` / `EN` / `ML_SCRIPT` and lacks `MessageLanguageMetadata` sidecars).
5. **Five behavioural dimensions & labels (`present`, `absent`, `unknown`, `not_applicable`, `unknown_reason`, evidence spans, conversation-level labels, rationales):**
   - In `batch_01`, all 245 template rows are blank (`PENDING`) and were never coerced to `absent`.
   - In English (`754` messages) and PR #7 Manglish (`685` messages), every `stage_labels`, `evidence_spans`, `conversation_labels`, and `label_rationale` list is empty (`[]`) with `review_status: "PENDING"`.
   - **Previous PDF annotator attempt deviation (`docs/datasets/english/d2_field_mapping.md`):** An earlier `annotator_01_annotation_template_updated` PDF export had blank `actor_b` labels (instead of `not_applicable`), literal `"blank"` inside `unknown_reason` on `present`/`absent` rows, and truncated text—hence invalid under D2 and rejected.
6. **Non-target and system messages:** `batch_01` system messages (`2`) are excluded from CSV templates and `build_message_windows()`; non-target rows (`22` messages) are flagged `actor_role=non_target` so `annotate.py` enforces `not_applicable` on submission.

---

## E. Multilingual Data Readiness

- **D5 stage-classification side (`EN`, `MANGLISH`, `ML_SCRIPT`, `MIXED_EN_ML`):**
  - Gold-labeled D2 conversations available across all 4 language forms: **0** (`0` annotated in `batch_01`, `0` converted in `english`, `0` converted/verified in PR #7 Manglish).
  - `ml/data/export.py` does not emit `language_metadata.jsonl` on its own when called directly, and `ml/configs/stage.yaml` currently sets `language_metadata_filename: null`. *(Our updated `ml/data/annotate.py:export_gold_batch()` now emits `language_metadata.jsonl` automatically from `authoring_metadata.language_style`.)*
- **D4 token LID side (`EN`, `MANGLISH`, `ML_SCRIPT`, `OTHER`, `PUNCT`):**
  - Mapped WoLLaI Mal-Eng (`PR #8`): `3,358` accepted sentences (`15,813` tokens) covering **only 3 classes**: `EN` (`9,145`), `MANGLISH` (`6,360`), `OTHER` (`308`).
  - **Missing classes:** `ML_SCRIPT` = **0 tokens**, `PUNCT` = **0 tokens**.
  - **Unresolved hybrid `Mix`:** `9,043` of `12,401` WoLLaI sentences (**72.9%**) contain `Mix` tokens (e.g., `beachil`, `college-il`) and are quarantined in `needs_review_mix.jsonl` pending a team labeling convention.

---

## F. Anjum PR #7 Assessment (`Anjumie:feature/manglish-dataset`, OPEN)

- **Scope & counts:** 6 added files (`kaaval_ai_manglish_v1.jsonl` with **100 conversations / 685 messages / 5,064 tokens**, plus spelling variations (`147`), uncertain expressions (`68`), summary, unresolved issues, and validation report).
- **Schema compatibility with D2:** **Incompatible directly** (`extra="forbid"` rejects `speaker`, `original_text`, `timestamp_offset_minutes`, `language_label`, `normalized_manglish`, `malayalam_script`, `english_gloss`, `token_labels`, `stage_labels`, `evidence_spans`, `context`, `review_status`, `scenario_type`, `scenario_description`, `source_type`, `conversation_labels`, `label_rationale`, `quality_flags`, `synthetic`). Like Aditya's English JSONL, it requires a dedicated non-destructive adapter (not written yet for Manglish) and explicit `target_actor_id` + `template_family` assignment before D2 ingestion.
- **Validation failures (5 of 17 checks in `kaaval_ai_manglish_v1_validation_report.md`):**
  - **Check 7:** `2` normalized-sentence mismatches (`SYN_ANJ_0001_M005`, `SYN_ANJ_0004_M006`), plus `0` non-empty `stage_labels`/`evidence_spans`.
  - **Check 11:** `15` of `22` batch-1 `MIXED` messages violate the structural multi-word `MIXED` rule (`D-03`); `38` borderline label warnings across batches 1–3 (`D-11`).
  - **Check 13:** `1` normalization convention violation in batch 1 (`D-02`, `kettappo` vs `kettappol`).
  - **Check 14:** Cross-batch token mapping drift (`5` normalized tokens with multiple Malayalam script renderings, `3` original tokens normalized inconsistently, `2` normalized tokens with multiple token-language tags; `D-04`..`D-09`).
  - **Check 16:** `3` misattributed quality-flag message pointers in batch 1 (`SYN_ANJ_0004_M001`, `0009_M003`, `0010_M007`; `D-10`).
- **Missing metadata & labels:** `0` `target_actor_id` assignments, `0` `template_family` assignments, `685 / 685` messages `PENDING` with empty `stage_labels` / `evidence_spans` / `conversation_labels`, and **nothing is native-speaker verified** (`64 / 68` uncertain expressions flagged for native Malayalam speaker review; `17` flagged for owner decision).
- **Disposition:** Do **not** merge into `main` or copy PR #7 files into the repo as gold data. Preserve all `68` uncertain expressions and `56` quality flags in coordinator sidecars for human native-speaker review, resolve D-01..D-10, and build a Manglish D2 adapter (parallel to `ml/data/english_adapter.py`) once target actors, families, and human annotations exist.

---

## G. Aparna PR #8 Assessment (`feature/d4-lid-manglish-resources`, OPEN)

- **Scope & quality:** Clean, isolated, non-intrusive PR (`6` files: `ml/data/lid_map.py`, `ml/data/lid_validate.py`, `ml/resources/manglish_neutral.json`, `ml/tests/fixtures/lid_neutral_fixtures.json`, `ml/tests/test_lid_resources.py`, `docs/d4_readiness_report.md`; `0` changes to D5/backend/frontend).
- **LID mapping & validation:** `lid_map.py` maps CC BY 4.0 WoLLaI (`12,401` sentences) into D4 `LidWordRecord` splits (`3,358` accepted sentences: `train=2,351`, `dev=502`, `test=505`) with SHA-256 sentence-signature grouping (`0` cross-split exact duplicate leakage, `0` non-NFC tokens, `0` script/punct mismatches).
- **Missing classes & unresolved `Mix`:** `lid_validate.py` accurately flags `missing_d4_label_classes: ["ML_SCRIPT", "PUNCT"]` (`0` tokens each) and quarantines `9,043` `Mix` sentences (**72.9%**) in `needs_review_mix.jsonl` rather than guessing labels. **Full 5-class D4 MuRIL training is NOT ready yet.**
- **Neutral Manglish lexicon (`manglish_neutral.json`):** Contains `60` harmless everyday words across `9` categories, explicitly marked `"human_verified": false` and `needs_native_speaker_review: true` (including ambiguous homograph flags like `kollam`).
- **Baseline status:** Character N-gram Naive Bayes dev accuracy `0.9722` / macro-F1 `0.8865` over the 3 present classes (`OTHER` precision `0.5714` on `44` tokens). **No MuRIL LID model has been trained.**
- **D4-to-D5 integration requirements:**
  1. D4 uses word-level labels (`EN`, `MANGLISH`, `ML_SCRIPT`, `OTHER`, `PUNCT`), whereas PR #7 / Aditya synthetic datasets use message-level (`ENGLISH`, `MANGLISH`, `MALAYALAM_SCRIPT`, `MIXED`, `OTHER`) and D5 subgroup metadata uses (`EN`, `MANGLISH`, `ML_SCRIPT`, `MIXED_EN_ML`) — an explicit adapter is required.
  2. Never mix synthetic grooming chats into public Kaggle D4 uploads.
  3. Add near-duplicate leakage check to `lid_validate.py` before final D4 MuRIL training.

---

## H. Annotation Workflow Gaps (and Isolated Fix Applied)

Prior to this audit, `ml/data/annotate.py` only supported `prepare-packet` (blank CSV generation) and `convert-csv` (single annotator `AnnotatorSubmission` JSON). It lacked CLI support for annotator assignment, 20%+ double-annotation tracking, disagreement extraction into a blinded adjudication CSV, `AdjudicationRecord` generation, Cohen's kappa export, and end-to-end gold export.

### Minimal Isolated Changes Applied
- **`ml/data/annotate.py`** (purely additive; zero changes to `schemas.py`, `config.json`, `validate.py`, `kappa.py`, `split.py`, `leakage.py`, `export.py`, or existing `prepare-packet` / `convert-csv` behavior):
  - Added `assign_annotation_packets` (`assign-packets` CLI): creates auditable `assignment_manifest.json` enforcing $\ge 20\%$ double annotation on `train`, `100%` on `dev`/`test`, and explicit `sexualization_blocked` governance flag.
  - Added `prepare_adjudication_csv` (`prepare-adjudication` CLI): identifies all `(conversation_id, message_id, dimension)` disagreements via `find_disagreed_message_stages`, computes Cohen's kappa / Krippendorff's alpha via `compute_stage_agreement`, and writes a blinded `adjudication.csv`.
  - Added `csv_to_adjudications` / `write_adjudications` (`convert-adjudication` CLI): validates adjudicator independence (`adjudicator_id` $\notin$ annotators), SHA-256 text immutability, and label/`unknown_reason` rules into D2 `AdjudicationRecord` JSONs.
  - Added `export_gold_batch` (`export-gold` CLI): runs `validate_dataset`, `detect_leakage`, and `export_dataset` with explicit `ExportAuthorization`, enforces the `sexualization` written-approval gate (`sexualization_approved=False` blocks positive `sexualization` exports), and validates/writes `language_metadata.jsonl` from `authoring_metadata.language_style`.
- **`ml/tests/test_annotate.py`:** Added `test_assignment_adjudication_kappa_and_gold_export_workflow` and `test_workflow_edge_cases_and_fail_closed_guards` covering assignment, disagreement detection, kappa report, incomplete-submission rejection, adjudicator-independence rejection, adjudication validation, `sexualization` block enforcement, overwrite/partial-export protection, and D2 gold export with `language_metadata.jsonl` (**124/124 tests pass**).
- **Remaining non-code operational gaps:**
  - `ml/data/annotate.py` currently targets `pilot_conv_*.json` envelopes; Aditya's English (`aditya_english_sample.jsonl`, `kaaval_ai_english_negatives_v1.jsonl`) and Anjum's Manglish (`kaaval_ai_manglish_v1.jsonl`) must first be converted into D2 `pilot_conv_*.json` / `ConversationRecord` packets with confirmed `target_actor_id` and `template_family`.
  - **Sexualization restriction impact:** Because `sexualization` authoring/annotation remains **blocked until written ethics/institutional approval is confirmed**, `1` of the `20` planned pilot conversations (`pilot_plan.md`) cannot be authored/annotated yet, and in any annotated batch lacking `sexualization` positives, D5 `sexualization` binary `F1` / `PR-AUC` will remain `null` / uncalibrated and cannot be evaluated until approved non-explicit examples are added.

---

## I. D5 Training Readiness (`ml/train/stage_train.py`, `ml/configs/stage.yaml`)

| Requirement | Code / Config Support | Current Readiness |
|---|---|---|
| 70/15/15 split grouped by `template_family` | Implemented (`ml/data/split.py`, `stage.yaml`, `verify_no_family_leakage`) | **Blocked on data** (`0` exported records; `120` English & `100` Manglish lack `template_family`) |
| MuRIL primary (`google/muril-base-cased`) & XLM-R comparison (`FacebookAI/xlm-roberta-base`) | Implemented (`stage.yaml`, `--pretrained-name` override) | **Ready in code**; weights not downloaded locally |
| Per-label & per-language P/R/F1, Macro-F1, PR-AUC | Implemented (`ml/eval/metrics.py` + `evaluate_stage_predictions_with_subgroups`) | **Partial** — requires `language_metadata_filename` in `stage.yaml` (currently `null`) pointing to `language_metadata.jsonl` |
| False-positive rate on neutral hard negatives | Implemented in `metrics.py` (`is_hard_negative`), **NOT wired in `train_stage_model()`** | **Gap in `train_stage_model()`**: passes `hard_negative_ids=None` to `message_predictions_to_eval_samples()`, so `hard_negative_fpr` is `null` unless evaluated via separate script/harness |
| Dev-only threshold tuning & held-out test eval | Implemented (`tune_stage_thresholds_on_dev` rejects `train`/`test`; evaluates `test` separately) | **Ready in code** |
| Reproducible seeds (`13`, `42`, `2026`) | Implemented (`stage.yaml:training.seeds: [42, 13, 2026]`, `--seed`) | **Ready in code** |
| Model card & experiment config snapshot | Implemented (`generate_model_card_stub`, `training_config.json`, `metrics.json`) | **Ready in code** |

### Hardware & Environment Audit (Observed Now)
- **GPU:** `NVIDIA GeForce RTX 2050`, `4096 MiB` total VRAM (`3760 MiB` free).
- **System Memory:** `14 GiB` total RAM, `7.5 GiB` available (`539 MiB` strictly free, `7.5 GiB` buff/cache), `4.0 GiB` swap.
- **Python Environment (`ml/.venv`):** `torch 2.16.0+cu132`, `transformers 5.27.1`, `accelerate 1.16.0`, `pydantic 2.14.4`, `pyyaml 6.0.5` installed; **`datasets` and `scikit-learn` (`sklearn`) are NOT installed** (not required by current pure-NumPy `baselines.py` or `stage_train.py`, though `kaggle`/HF scripts may expect them).
- **OOM Risk on Current `stage.yaml` Defaults:** `stage.yaml` sets `fp16: false`, `per_device_train_batch_size: 8`, `max_seq_length: 256`, with no `gradient_accumulation_steps` or `gradient_checkpointing`. Because `google/muril-base-cased` (~237M params) and `FacebookAI/xlm-roberta-base` (~278M params) have large multilingual embedding tables, **FP32 training with `batch_size=8, max_seq_length=256` will likely exceed 4 GB VRAM on the RTX 2050** and pressure system RAM. Before launching real D5 training locally, override/configure `fp16: true`, `per_device_train_batch_size: 2` or `4` with `gradient_accumulation_steps: 4` or `2`, `max_seq_length: 128`–`192` (or run on Kaggle GPU).

---

## J. Exact Blockers and Severity

| # | Blocker | Severity | Impact |
|---|---|---|---|
| 1 | **Zero human-annotated or adjudicated D2 conversations (`0 / 225`)** | **Critical** | No `data/exported/{train,dev,test}.jsonl` exists; D5 training and evaluation cannot start. |
| 2 | **Missing `target_actor_id` (`220` convs) and `template_family` (`220` convs) across PR #2 English (`120`) and PR #7 Manglish (`100`)** | **Critical** | Blocks D2 validation, leakage-safe 70/15/15 family splitting, and annotator packet generation for 97.8% of authored conversations. |
| 3 | **PR #7 Manglish schema mismatch + 5 failed validation checks + unverified linguistic entries (`68` uncertain, `56` flags)** | **High** | Cannot be converted to D2 without fixing batch-1 errors (`D-01`–`D-03`, `D-10`, check 13/14), native Malayalam verification, and a Manglish-to-D2 adapter. |
| 4 | **`sexualization` dimension blocked pending written approval** | **High** | Prevents authoring/annotating `sexualization` pilot/training positives; `sexualization` F1/PR-AUC remains unmeasurable. |
| 5 | **Branch divergence (`pr-3-test` is behind `origin/main` by PR #2/#3; PR #7 & PR #8 open)** | **High** | Local workspace lacks merged `english_adapter.py` and English dataset; PR #7/#8 are unmerged. |
| 6 | **D4 missing `ML_SCRIPT` & `PUNCT` (`0` tokens) and unresolved 72.9% hybrid `Mix` (`9,043` sentences in PR #8)** | **High** | Blocks full 5-class D4 MuRIL training and D4-to-D5 word/message label integration. |
| 7 | **4 GB RTX 2050 VRAM vs FP32 `batch_size=8` in `stage.yaml` + `train_stage_model()` not passing `hard_negative_ids` / `language_metadata_filename: null`** | **Medium** | High risk of CUDA OOM on local GPU; hard-negative FPR and per-language metrics would be skipped (`null` / `unspecified`) during `train_stage_model()` unless configured. |

---

## K. Task Breakdown by Team Member

- **Nikitha (ML Lead):**
  - Sync local `main` / working branch safely with `origin/main` after reviewing/stashing uncommitted changes (`ml/train/stage_train.py`, `ml/tests/test_stage_train.py`, `.gitignore`, `annotation_workflow.md`).
  - Obtain written approval status for non-explicit `sexualization` examples (or keep `sexualization` formally held out and documented).
  - Review PR #8 and decide with team on D4 `Mix` policy (`needs_review_mix.jsonl`) and D4↔D5 label adapter; review PR #7 blockers before any merge.
  - Wire `hard_negative_ids` (from `authoring_manifest.json` / sidecar) into `stage_train.py` evaluation and tune `fp16` / batch size for 4 GB VRAM (or set up Kaggle GPU run).
  - Coordinate blind packet generation (`assign-packets`, `prepare-packet`), Cohen's kappa check (`prepare-adjudication`), third-party adjudication (`convert-adjudication`), and final encrypted `export-gold`.
- **Anjum (Manglish Dataset & PR #7):**
  - Fix the 5 failed validation checks in PR #7 (`D-01`, `D-02`, `D-03`, `D-10`, check 13/14) and resolve the `68` uncertain expressions + homographs (`D-04`–`D-09`) with native Malayalam review.
  - Supply explicit `target_actor_id` and `template_family` mappings for the 100 Manglish conversations (without fabricating stage labels) and participate as an independent human annotator on blind packets.
- **Aparna (D4 LID & Native Malayalam Review, PR #8):**
  - Lead team decision on hybrid `Mix` tokens (`9,043` sentences in `needs_review_mix.jsonl`).
  - Add licence-approved `ML_SCRIPT` (e.g., from CC0 `Bhasha-Abhijnaanam`) and `PUNCT` coverage so all 5 D4 classes are populated, and add near-duplicate checking to `lid_validate.py`.
  - Complete native Malayalam speaker verification on `ml/resources/manglish_neutral.json` (`60` entries, setting `"human_verified": true` once verified) and `lid_neutral_fixtures.json`, plus serve as independent annotator / adjudicator for Malayalam/Manglish chats.
- **Aditya (English Dataset & D2 Integration, PR #1/#2):**
  - Confirm `target_actor_id` assignments and assign distinct `template_family` IDs for all `120` English conversations (`10` `aditya_english_sample.jsonl` + `110` `kaaval_ai_english_negatives_v1.jsonl`) in `ml/data/pilot_assignments_english.json`, plus author positive English non-sexualization conversations (`trust`, `isolation`, `secrecy`, `coercion`) as needed.
  - Clean up duplicate/superseded open PR #1 (since PR #2 merged) and untracked `backend/scripts/data/validate_dataset.py` duplicates once synced with `origin/main`.
  - Participate as an independent human annotator / third-party adjudicator on assigned blind packets.

---

## L. Prioritized 7-Day Action Plan

- **Day 1 (Repo Sync & Governance):** Back up local uncommitted diffs on `pr-3-test`, sync with `origin/main`, confirm written status of the `sexualization` restriction, and record team policy on D4 `Mix` tokens.
- **Day 2 (Target Actors, Families & Pilot Completion):** Finalize `target_actor_id` and `template_family` registries for Aditya's `120` English conversations; author the remaining `14` non-sexualization pilot conversations (`pilot-conv-006`..`019`, holding `sexualization` unless written approval arrives); run `ml.data.audit` (`0` errors).
- **Day 3 (PR #7 Cleanup & Manglish Adapter):** Anjum fixes PR #7 checks 7/11/13/14/16 and resolves uncertain expressions with Aparna; build non-destructive Manglish-to-D2 adapter (modeled on `english_adapter.py`) keeping PR #7 raw files outside `main` until verified.
- **Day 4 (D4 Verification & 5-Class Coverage):** Native Malayalam verification of `manglish_neutral.json` (`PR #8`); add CC0 `ML_SCRIPT` + `PUNCT` sources to D4 and validate `0` cross-split leakage before merging PR #8.
- **Day 5 (Blind Double Annotation — Pilot + First Batches):** Run `ml.data.annotate assign-packets` ($\ge 20\%$ `train`, $100\%$ `dev`/`test`) and `prepare-packet`; complete independent human CSV annotations in isolated encrypted folders (`0` blank cells, `not_applicable` on non-target turns).
- **Day 6 (Kappa, Adjudication & Leakage-Safe Gold Export):** Run `convert-csv`, `prepare-adjudication` (compute Cohen's kappa & Krippendorff's alpha), independent third-party `convert-adjudication`, and `export-gold` to produce encrypted `train.jsonl`, `dev.jsonl`, `test.jsonl`, `manifest.json`, and `language_metadata.jsonl`.
- **Day 7 (Pre-Training Dry Run & Hardware Verification):** Wire `hard_negative_ids` and `language_metadata.jsonl` in D5, verify `fp16: true` + `batch_size=2`/`4` + `grad_accum` memory footprint on RTX 2050 (or Kaggle GPU), and run D3 baselines (`LexiconBaseline`, `TfidfLogisticBaseline`) on the exported pilot/dev set before scheduling full MuRIL vs XLM-R runs across seeds `13`, `42`, `2026`.

---

## M. Final Verdict

- **Engineering implementation:** **COMPLETE** *(D2 schema/validation/splitting/leakage/kappa/export, D3 metrics/baselines, D4 LID mapping/validation, and D5 masked multi-label pipeline are implemented and unit-tested with 124 passing tests; minor remaining wiring needed for D5 `hard_negative_ids`, 4 GB VRAM `fp16`/batch tuning, and a Manglish-to-D2 adapter).*
- **Dataset annotation:** **INCOMPLETE** *(0 of 225 authored conversations are human-annotated, adjudicated, or gold-exported; 15 of 20 pilot conversations remain unauthored; `sexualization` remains blocked pending written approval).*
- **Model training readiness:** **INCOMPLETE** *(no exported `data/exported/{train,dev,test}.jsonl`, PR #7 & PR #8 open with unverified/missing language classes, `pr-3-test` behind `origin/main`, and 4 GB RTX 2050 VRAM constraints unmitigated in `stage.yaml` defaults).*
- **Overall ML work package:** **INCOMPLETE** *(the engineering framework is ready, while human dataset completion, metadata alignment, and multilingual annotation remain the critical path before D5 training).*
