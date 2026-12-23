# KAAVAL-AI — D4 Language Identification & Manglish Readiness Report

**Author:** Aparna (`AparnaSS07`)  
**Branch:** `feature/d4-lid-manglish-resources`  
**Date:** 23 December 2026  
**Scope:** D4 Language Identification (LID) resources, dataset audit, mapping, validation, neutral Manglish lexicon, test fixtures, Kaggle wrapper verification, and Character N-gram Naive Bayes baseline dry-run.  
**Status:** Readiness complete for the resource/baseline stage. **No MuRIL model has been trained.**

---

## 1. Existing D4 Implementation Overview

Inspected directly on `main` (`20bd51d`). No existing D4 training, config, backend, frontend, or D5 files were modified.

| File | Current Role | Status | Owner / Change Policy |
|---|---|---|---|
| `ml/configs/lid.yaml` | Defines `google/muril-base-cased`, `max_seq_length: 128`, 5 labels (`EN: 0`, `MANGLISH: 1`, `ML_SCRIPT: 2`, `OTHER: 3`, `PUNCT: 4`), `ignore_index: -100`, `subtoken_alignment_policy: "first_subtoken_only"`, `data/lid/{train,dev,test}.jsonl`, early stopping on `macro_f1`, and Naive Bayes parameters (`2–5` char n-grams, `alpha: 1.0`). | Complete | Shared D4 config — unchanged |
| `ml/train/lid_train.py` | Strict Pydantic config & `LidWordRecord` validation (`tokens`, `labels`, optional `sentence_id`, `extra="forbid"`), sub-token alignment, macro-F1 & per-class metrics, `CharNgramNaiveBayesLID` baseline, and lazy-imported Hugging Face `train_muril_lid`. | Complete | Shared D4 trainer — unchanged |
| `ml/notebooks/lid_kaggle.py` | Thin Kaggle runner discovering a single dataset folder under `/kaggle/input` containing `train.jsonl` and `dev.jsonl` (optional `test.jsonl`) and writing outputs under `/kaggle/working`. | Complete | Shared D4 runner — unchanged |
| `backend/app/services/intelligence.py` | Contains inline Malayalam Unicode regex (`[\u0D00-\u0D7F]`) and Manglish hint regex (`_MANGLISH_HINT_RE`). No standalone Manglish service or JSON lexicon existed previously. | Existing backend | Backend owner — unchanged |
| `ml/train/stage_train.py`, `ml/configs/stage.yaml`, `ml/tests/test_preprocess.py` | D5 stage-classification code (separate from D4). | Out of scope | D5 owner — unchanged |
| `ml/train/baselines.py`, `ml/eval/test_baselines.py` | D3 stage-classification baselines (separate from D4). | Out of scope | D3 owner — unchanged |

---

## 2. Public Dataset Inventory & Licence Review

| Dataset | Official Source / URL | Verified Licence | Academic / Modify / Commercial | Annotation Type | Verified / Reported Size (Malayalam) | Classification |
|---|---|---|---|---|---|---|
| **WoLLaI Mal-Eng** (V1, Jan 2024) | `https://data.mendeley.com/datasets/tzrcrrwz4n/1` (DOI: `10.17632/tzrcrrwz4n.1`) | **CC BY 4.0** (verified directly on Mendeley page) | Yes / Yes / Yes (with attribution) | Word/token-level (`Sentence#`, `Word`, `Language`: `Eng`, `Mal`, `Mix`, `Othr`) | Webpage states 12,402 sentences; actual `Wollai_Mal_Eng_dataset.csv` has **12,401 unique `Sentence#` values / 73,230 non-empty tokens** | **Approved — Primary Source** |
| **Google Dakshina (`ml`)** | `https://github.com/google-research-datasets/dakshina` | **CC BY-SA 4.0** | Yes / Yes (ShareAlike + attribution) / Yes (ShareAlike + attribution) | Word-level lexicon TSVs + sentence-level parallel native/Romanized | ~10,000 parallel sentences + lexicon files | **Approved — Supplementary Reference Only** (ShareAlike applies to redistributed derivatives) |
| **AI4Bharat Bhasha-Abhijnaanam** | `https://huggingface.co/datasets/ai4bharat/Bhasha-Abhijnaanam` | **CC0-1.0** | Yes / Yes / Yes | **Sentence-level only** (`mal_Mlym`, `mal_Latn`) | 5,628 native + 4,617 Romanized | **Approved — Reference / Eval Only** (do not fabricate token-level labels) |
| **AI4Bharat Aksharantar (`mal`)** | `https://huggingface.co/datasets/ai4bharat/Aksharantar` | **CC BY** (manual) / **CC0** (mined) | Yes / Yes (attribution for CC BY) / Yes | Word-level transliteration pairs only | Exact `mal.zip` count not yet verified on download | **Approved — Lexicon Reference Only** |
| **CoLI-Dravidian @ FIRE (2024/2025)** | GitHub/Codabench/CEUR-WS (e.g. `SonithD/CoLI-Dravidian_2024`) | **Unverified competition terms** | Unverified | Token-level | Unverified | **Requires Further Licence Verification** (not downloaded) |
| **DravidianCodeMix (Mal-Eng)** | `https://zenodo.org/records/4750858` (DOI: `10.5281/zenodo.4750858`) | **CC BY 4.0** | Yes / Yes / Yes | Comment-level sentiment / offensive labels (not LID) | ~19,616–20,010 YouTube comments | **Not Suitable** (wrong labels + offensive text) |

---

## 3. Approved Dataset Selection & Attribution

- **Selected primary dataset:** **WoLLaI Mal-Eng** (`Wollai_Mal_Eng_dataset.csv`, 2.03 MB), kept strictly locally in gitignored `data/lid/raw/` (never committed to Git).
- **Required attribution:**  
  `CP, AFSAL; KS, Kuppusamy (2024), "WoLLaI Mal-Eng: Word Level Language Identification of Malayalam-English Code-Mixed Text", Mendeley Data, V1, doi: 10.17632/tzrcrrwz4n.1`
- **Actual CSV inspection notes:**
  - Actual columns are **Title Case**: `Sentence#`, `Word`, `Language` (webpage prose mentions lowercase `sentence#`, `words`, `language`).
  - `85,630` total CSV rows = `73,230` non-empty token rows + `12,400` blank separator rows.
  - `0` missing `Word` or `Language` values; `0` malformed rows.
  - Raw source label counts: `Eng`: `35,524` (48.5%), `Mal`: `19,434` (26.5%), `Mix`: `13,932` (19.0%), `Othr`: `4,340` (5.9%).
  - **Critical finding:** `Has Malayalam Unicode = 0` and `Pure punctuation = 0`.

---

## 4. Dataset Mapping Procedure (`ml/data/lid_map.py`)

Mapping rules into the strict D4 schema (`tokens`, `labels`, `sentence_id`):

- `Eng` → `EN`
- `Mal` → `MANGLISH` (or `ML_SCRIPT` if Malayalam Unicode `\u0D00-\u0D7F` is present)
- `Othr` → `OTHER`
- Pure Unicode punctuation token → `PUNCT`
- `Mix` (English stem + Malayalam suffix, e.g., `beachil`, `stationile`, `officermaar`): **Default policy `--mix-policy exclude_and_log`** — sentences containing any `Mix` token are **excluded from auto-mapped splits** and saved in `data/lid/mapped/needs_review_mix.jsonl` for manual/team policy review rather than guessing a label. Optional flags `--mix-policy other` and `--mix-policy manglish` exist only if explicitly approved by the team.

### Mapping Results (`seed=42`, `mix_policy=exclude_and_log`, 70/15/15 grouped splits)

- **Raw sentences:** `12,401`
- **Accepted clean sentences (no `Mix` tokens):** `3,358` (`15,813` tokens)
- **Excluded sentences with `Mix` tokens (saved to `needs_review_mix.jsonl`):** `9,043` (72.9% of all sentences)
- **Unsupported / malformed:** `0` / `0`
- **Exact duplicate sentences in accepted set:** `67` (grouped together before splitting to prevent leakage)

| Split | Sentences | Tokens | `EN` | `MANGLISH` | `ML_SCRIPT` | `OTHER` | `PUNCT` | Within-Split Exact Dups |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `train` | 2,351 | 11,078 | 6,399 | 4,458 | 0 | 221 | 0 | 48 |
| `dev` | 502 | 2,373 | 1,378 | 951 | 0 | 44 | 0 | 9 |
| `test` | 505 | 2,362 | 1,368 | 951 | 0 | 43 | 0 | 10 |
| **Total** | **3,358** | **15,813** | **9,145** | **6,360** | **0** | **308** | **0** | **67** |

---

## 5. Token Alignment & Validation (`ml/data/lid_validate.py`)

Verified on `data/lid/mapped/`:
- `valid`: **`true`**
- `error_count`: **`0`** (all records pass `LidWordRecord` schema, label validity, non-empty tokens, and equal token/label length)
- `non_nfc_tokens`: **`0`**
- `script_label_mismatch_count`: **`0`**
- `punct_label_mismatch_count`: **`0`**
- `cross_split_exact_duplicate_leakage`: `train_vs_dev: 0`, `train_vs_test: 0`, `dev_vs_test: 0`
- `warning_count`: **`1`** — `missing_d4_label_classes: ["ML_SCRIPT", "PUNCT"]`

---

## 6. Manglish Neutral Resource (`ml/resources/manglish_neutral.json`)

- **Entries:** `60` neutral everyday Malayalam words in Roman script with spelling variants, NFC-normalized Malayalam script equivalents, and English glosses.
- **Categories (9):** `greetings`, `family`, `food`, `education`, `travel`, `time`, `weather`, `common_actions`, `everyday_expressions`.
- **Safety & honesty:** Strictly harmless vocabulary (no grooming/abusive/sensitive content). Marked `"human_verified": false` and `needs_native_speaker_review: true` pending native Malayalam speaker check.
- **Evidence policy:** LID and normalization support only — original message text must never be overwritten.

---

## 7. Neutral Test Fixtures (`ml/tests/fixtures/lid_neutral_fixtures.json`)

- **Fixtures:** `18` harmless everyday cases (`3` each for `english`, `malayalam_script`, `manglish`, `mixed_en_manglish`, `mixed_ml_script_en`, `ambiguous_romanized`).
- **Ambiguous / uncertain cases:** `4` flagged `is_ambiguous: true` (all 4 with `expected_token_labels: null`, including `LID-FIX-009` (`dosa`), `Kollam`, `college-il`, and `padam`), intentionally refusing to force confident labels without guideline/context confirmation.
- **Safety:** `contains_real_messages: false`, `contains_grooming_content: false`.

---

## 8. Character N-gram Naive Bayes Baseline Verification (Task 7)

Ran via the existing `ml.notebooks.lid_kaggle` wrapper (`--skip-muril`) on the mapped WoLLaI splits (`train`: 2,351 sentences, `dev`: 502 sentences; `test` split untouched).

- **Features:** Word-boundary character n-grams `2–5`, lowercased, Laplace smoothing `alpha = 1.0`.
- **Dev Accuracy:** **`0.9722`** (`97.22%`, `2,373` tokens)
- **Dev Macro-F1 (over 3 present classes):** **`0.8865`**

| Class | Precision | Recall | F1 | Support | TP | FP | FN |
|---|---:|---:|---:|---:|---:|---:|---:|
| `EN` | 0.9860 | 0.9717 | 0.9788 | 1,378 | 1,339 | 19 | 39 |
| `MANGLISH` | 0.9820 | 0.9758 | 0.9789 | 951 | 928 | 17 | 23 |
| `OTHER` | 0.5714 | 0.9091 | 0.7018 | 44 | 40 | 30 | 4 |
| `ML_SCRIPT` | `null` | `null` | `null` | 0 | 0 | 0 | 0 |
| `PUNCT` | `null` | `null` | `null` | 0 | 0 | 0 | 0 |

**Interpretation & caveat:** High `EN`/`MANGLISH` F1 reflects clean, non-`Mix` sentences from a single source corpus. `OTHER` precision (`0.5714`) is substantially weaker due to low support (`44` tokens). **No MuRIL results are reported because MuRIL has not been trained yet.**

**Code observations on existing `lid_train.py` (no edits made):**
1. `run_naive_bayes_baseline()` evaluates `dev_path` only (does not evaluate `test_path`).
2. `char_ngram` baseline operates token-independently (no surrounding sentence context).

---

## 9. Kaggle Wrapper Verification (`ml/notebooks/lid_kaggle.py`, Task 6)

Verified via both automated unit tests (`ml/tests/test_lid_resources.py`) and real local dry-run (`--input-root data/lid --working-root data/lid/kaggle_dryrun --skip-muril`):
- Reads from `/kaggle/input` (or `--input-root`), auto-discovers a single folder with `train.jsonl` + `dev.jsonl`.
- Raises clear `FileNotFoundError` when input dir is missing/empty and `RuntimeError` when multiple candidate dataset folders exist.
- Writes outputs to `/kaggle/working/models/lid_muril`, `/kaggle/working/metrics.json`, and `/kaggle/working/naive_bayes_metrics.json`.
- **Minor gap noted:** `lid_kaggle.py` does not automatically run `ml.data.lid_validate` before training — run `python -m ml.data.lid_validate` prior to uploading/training.
- **Privacy rule:** Do **not** upload private messages, personal conversations, restricted datasets, or synthetic grooming conversations to Kaggle.

---

## 10. Automated Tests Summary

Command: `python -m pytest ml/tests/test_lid_resources.py -v`  
Result: **`6 passed in 1.15s`**

Tests cover:
1. `manglish_neutral.json` schema, 9 categories, unique IDs/variants, NFC Malayalam Unicode, review flags.
2. `lid_neutral_fixtures.json` 6 categories, alignment, valid D4 labels, ambiguous cases.
3. `lid_map.py` + `lid_validate.py` end-to-end mapping, `Mix` exclusion/logging, duplicate grouping, `PUNCT` handling.
4. `lid_validate.py` detection of invalid labels, cross-split leakage, and script/label mismatches.
5. `lid_train.py` config validation, `LidWordRecord` strictness, sub-token alignment (`first_subtoken_only` & `all_subtokens`), metrics, and `CharNgramNaiveBayesLID` determinism.
6. `lid_kaggle.py` discovery, missing/ambiguous folder errors, output path mapping, and NB baseline execution.

---

## 11. Expected Language-Identification Errors & Known Limitations

- **Hybrid `Mix` tokens (72.9% of WoLLaI sentences):** English stems with Malayalam suffixes (e.g., `beachil`, `stationile`, `college-il`) are unresolved pending team annotation policy.
- **Missing D4 classes in WoLLaI:** `ML_SCRIPT` (`0` tokens) and `PUNCT` (`0` tokens) are absent; additional licensed sources (e.g., verified `ML_SCRIPT` tokens from CC0 `Bhasha-Abhijnaanam` or explicit Unicode-script/punctuation rules) are needed before full 5-class MuRIL training.
- **Low `OTHER` precision (`0.5714`)** due to small support and named-entity overlap with Romanized words.
- **Ambiguous Romanized spellings & homographs** (e.g., `kollam` = "nice" vs Kollam city; `padam` = "lesson"/"movie"/"picture").
- **Short tokens & English loanwords** used inside Manglish sentences (e.g., `bus`, `dosa`, `class`).
- **Regional/dialectal spelling variation** not yet covered by a single lexicon and pending native Malayalam speaker review.
- **Near-duplicate leakage** is not yet checked (current validator checks exact normalized sentence duplicates only).

---

## 12. Integration Notes for Team (D5, Frontend, Backend)

- **D4 ↔ D5 label schema alignment warning:**
  - Existing D4 (`ml/configs/lid.yaml`) uses **word-level** labels: `EN`, `MANGLISH`, `ML_SCRIPT`, `OTHER`, `PUNCT`.
  - Aditya's and Anjum's synthetic conversation prompts use **message-level** labels: `ENGLISH`, `MANGLISH`, `MALAYALAM_SCRIPT`, `MIXED`, `OTHER` (and token-level `"MALAYALAM"`).
  - **Action needed:** Agree on an explicit adapter/mapping before combining D4 outputs with D5 synthetic datasets. Do **not** mix synthetic D5 grooming conversations into D4 public training data or Kaggle uploads.
- **D4 ↔ Frontend:** Keep original message text immutable; Malayalam Unicode requires UTF-8 NFC rendering alongside Romanized text and labels. No frontend files were modified in this PR.
- **D4 ↔ Backend:** No API endpoints, DB schemas, or `backend/app/services/intelligence.py` were modified.

---

## 13. Reproducible Execution Instructions

Run from repository root (`Kaaval-Ai/`):

1. Install lightweight dependencies (no `torch`/`transformers` needed): `python -m pip install numpy pydantic pyyaml pytest`
2. Validate existing D4 config: `python -m ml.train.lid_train --validate-only`
3. Map downloaded WoLLaI CSV (`data/lid/raw/Wollai_Mal_Eng_dataset.csv`): `python -m ml.data.lid_map`
4. Validate mapped train/dev/test splits: `python -m ml.data.lid_validate`
5. Run automated D4 tests: `python -m pytest ml/tests/test_lid_resources.py -v`
6. Run Naive Bayes baseline via Kaggle wrapper (dry-run, no MuRIL): `python -m ml.notebooks.lid_kaggle --input-root data/lid --working-root data/lid/kaggle_dryrun --skip-muril`

For future **MuRIL GPU training on Kaggle** (only after team approves `Mix` policy and adds `ML_SCRIPT`/`PUNCT` data):
1. Upload **only** licence-approved, validated `train.jsonl`, `dev.jsonl`, and `test.jsonl` as a private Kaggle dataset (never personal or synthetic grooming chats).
2. Run `python -m ml.notebooks.lid_kaggle --dataset-dir <your-dataset-folder>` in a GPU-enabled Kaggle notebook with `torch` and `transformers` installed.

---

## 14. Deliverables Matrix

| File Path | Purpose | Status | Validation | Data Type |
|---|---|---|---|---|
| `ml/data/lid_map.py` | Map WoLLaI CSV to D4 JSONL + grouped 70/15/15 splits + `Mix` review log | Complete | Unit-tested + run on real CSV | Script |
| `ml/data/lid_validate.py` | Validate D4 JSONL schema, alignment, Unicode, leakage, distribution | Complete | Unit-tested + run on mapped splits | Script |
| `ml/resources/manglish_neutral.json` | 60 neutral everyday Manglish entries (9 categories) | Draft (needs native speaker review) | Unit-tested | Neutral lexicon |
| `ml/tests/fixtures/lid_neutral_fixtures.json` | 18 neutral multilingual LID test fixtures (incl. 4 ambiguous) | Complete | Unit-tested | Test fixtures |
| `ml/tests/test_lid_resources.py` | 6 automated pytest checks for resources, scripts, NB baseline, Kaggle wrapper | Complete | `6 passed in 1.15s` | Tests |
| `docs/d4_readiness_report.md` | Full D4 readiness, licence audit, metrics, limitations, integration notes | Complete | Verified against outputs | Documentation |
| `data/lid/raw/Wollai_Mal_Eng_dataset.csv` | Downloaded WoLLaI V1 CSV (CC BY 4.0) | Local only (gitignored) | Inspected (`12,401` sentences) | Public dataset |
| `data/lid/mapped/*` | Mapped splits, `needs_review_mix.jsonl`, reports | Local only (gitignored) | Validated (`0` errors) | Derived public data |
| `data/lid/kaggle_dryrun/naive_bayes_metrics.json` | NB baseline dev metrics from Kaggle wrapper | Local only (gitignored) | Verified | Baseline metrics |

---

## 15. Remaining Work

1. Team decision on hybrid **`Mix` tokens** (`9,043` sentences in `needs_review_mix.jsonl`).
2. Add licence-approved **`ML_SCRIPT`** and **`PUNCT`** coverage to reach full 5-class training.
3. Native Malayalam speaker review of `ml/resources/manglish_neutral.json` and ambiguous fixtures.
4. Coordinate D4 ↔ D5 label-name mapping (`EN`/`MANGLISH`/`ML_SCRIPT`/`OTHER`/`PUNCT` vs `ENGLISH`/`MANGLISH`/`MALAYALAM_SCRIPT`/`MIXED`/`OTHER`).
5. Optional near-duplicate check across splits before final MuRIL training on Kaggle.
6. Run **Job 2** (auditing Aditya's + Anjum's combined synthetic conversation dataset) once Anjum finishes and pushes her files.