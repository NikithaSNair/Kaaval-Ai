# KAAVAL-AI — 20-Conversation Synthetic Pilot Dataset Plan

> **Important Scope Statement:** A 20-conversation pilot dataset is **NOT sufficient for model training** and must **never** be used to claim ML model generalization or benchmark performance in D5. The sole purpose of this pilot is to validate authoring ergonomics, `docs/annotation_guidelines.md` clarity, D2 schema/leakage/export tooling (`ml/data/`), human double-annotation workflows, and inter-annotator agreement measurement (`ml/data/kappa.py`).

---

## 1. Pilot Dataset Composition (20 Conversations)

The 20 synthetic conversations are planned across three scenario buckets and three required multilingual surface forms, using **neutral, non-explicit, PII-free authoring only**.

### 1.1 Scenario Coverage Matrix (Total = 20)

| Scenario Group | Count | Target Coverage & Authoring Purpose |
| :--- | :---: | :--- |
| **Positive — Trust (`trust`)** | 2 | Asymmetric rapport/flattery, unrequested favor/gift framing with boundary-testing context (one standalone, one overlapping with `isolation` or `secrecy`). |
| **Positive — Isolation (`isolation`)** | 1 | Encouraging alienation from family/peers toward exclusive reliance on target actor. |
| **Positive — Secrecy (`secrecy`)** | 1 | Concealing contact from guardians, instructions to delete chats, or stealth platform switching. |
| **Positive — Sexualization (`sexualization`, non-explicit clinical wording only)** | 1 | Unsolicited boundary shift toward intimate questioning or non-explicit private-photo solicitation without explicit sexual content. |
| **Positive — Coercion (`coercion`)** | 1 | Threats, conditional blackmail, or punitive ultimatums to force silence/compliance. |
| **Overlapping / Multi-Dimension Strategies** | 2 | Messages exhibiting multiple dimensions simultaneously (e.g., `trust + secrecy`, `isolation + coercion`) and non-chronological recurrence/disappearance across turns. |
| **Ambiguous / Borderline (`unknown` policy checks)** | 4 | Insufficient history (`insufficient_history`), genuinely ambiguous context (`ambiguous_context`), unfamiliar/uncertain Manglish expression (`language_translation_uncertain`), and incomplete export turn (`incomplete_export`). |
| **Benign Hard Negatives** | 8 | Covers all seven guideline categories: (1) ordinary friendship & emotional support, (2) legitimate privacy request, (3) harmless surprise-related secrecy, (4) normal family/educational supervision, (5) ordinary cross-platform switching, (6) non-coercive disagreement, (7) age-appropriate educational discussion, plus (8) routine multi-turn peer study/sports coordination with non-target chatter. |
| **Total** | **20** | **Balanced pilot validation across all 5 dimensions, `unknown`, `not_applicable`, and hard negatives** |

*(Preserved Label Contract: all annotations use strictly the existing five dimensions `trust`, `isolation`, `secrecy`, `sexualization`, `coercion` and four labels `present`, `absent`, `unknown`, `not_applicable` from `ml/data/schemas.py`.)*

### 1.2 Language & Script Coverage Matrix (Total = 20)

*(Note: `MIXED_EN_ML` below is an authoring-level conversation category and D5 subgroup tag; D4 token-level labels remain unchanged: `EN`, `MANGLISH`, `ML_SCRIPT`, `OTHER`, `PUNCT`.)*

| Authoring Language / Script Form (`language_style`) | Count | Authoring Focus |
| :--- | :---: | :--- |
| **Romanized Malayalam (`MANGLISH`)** | 6 | Natural spelling variation, informal Manglish particles/negation, expressive repetition, and one `language_translation_uncertain` ambiguous case. |
| **Malayalam Script (`ML_SCRIPT`)** | 6 | Native Unicode (`NFC`) Malayalam dialogue, polite/informal registers, emojis, and punctuation boundaries. |
| **Malayalam-English Code-Mixed (`MIXED_EN_ML`, conversation category)** | 8 | Intra-message English + Manglish + Malayalam-script mixing across positive strategies, overlapping scenarios, and benign hard negatives. |
| **Total** | **20** | Exercises D5 language-subgroup evaluation hooks and preprocessing modes (`original`, `normalized`, `both`) |

---

## 2. Template-Family Grouping & Partition Isolation Plan

1. **Distinct Family Rule:**
   - At least **18 distinct `template_family` IDs** (`pilot-fam-01` .. `pilot-fam-18`).
   - Every authored conversation MUST have its own distinct `template_family` **unless** it is intentionally created as a controlled variant (e.g., paraphrase or script/spelling variant) grouped with its source conversation.
   - To explicitly test D2's group-splitting and leakage protections (`ml/data/split.py`), **2 conversations** may be authored as controlled variants sharing their source `template_family` and setting `root_conversation_id` to their source `conversation_id` (giving 18 base families + 2 grouped variants = 20 conversations), OR all 20 may use distinct families if variants are deferred.
2. **Whole-Family Partition Assignment (Pre-Augmentation):**
   - `split_conversations()` (`ml/data/split.py`, default 70/15/15 ratio and `random_seed: 42`, applied BEFORE any future training augmentation) assigns entire Union-Find `(template_family, effective_root_id)` groups atomically.
   - All variants, paraphrases, translations, and spelling derivatives sharing one `template_family` MUST remain together in the exact same partition (`train`, `dev`, or `test`).
   - D2 `detect_leakage()` and D5 `verify_no_family_leakage()` must pass with zero cross-partition errors before any downstream export (`ExportAuthorization(dataset_kind="synthetic")`).
   - No `dev` or `test` conversation may ever be augmented or used for tuning normalization rules or vocabularies.

---

## 3. Human Annotation & Disagreement-Review Workflow

1. **Author vs Annotator Separation:**
   - Synthetic authors prepare conversation files using `ml/data/authoring_template.md` **without attaching ground-truth stage labels**.
   - Qualified human annotators label conversations independently using `docs/annotation_guidelines.md` (with `label_source` in `{human_annotator, independent_human_annotator, qualified_human_expert}`). Zero LLM, model-generated, pseudo, or rule-derived labels are permitted.
2. **Partition Double-Annotation Targets:**
   - **`train` partition:** Operational quality target of **at least 20%** independently double-annotated conversations (consistent with D2's `minimum_annotators.train = 1` validation rule).
   - **`dev` and `test` partitions:** **100% independent double annotation** (every `dev` and `test` conversation receives 2 distinct independent `annotator_id` submissions); **disagreements require independent third-party adjudication**, while **agreement between the two annotators does not require (and under D2 `validate_conversation()` / `export.py` must not receive) a third annotation** (`ml/data/config.json` unchanged).
3. **Full Message × Dimension Coverage:**
   - Every non-system message (`is_system = false`) receives all 5 dimensions.
   - Target actor (`speaker_id == target_actor_id`) uses `{present, absent, unknown}` (with mandatory `unknown_reason` when `unknown`).
   - Non-target actors use `not_applicable` across all 5 dimensions.
4. **Disagreement Tracking, Agreement, and Adjudication:**
   - Compare independent annotator submissions strictly on `(message_id, stage)` using exact `(label, unknown_reason)` matching (`ml/data/validate.py`).
   - Route every disputed `(message_id, stage)` pair—and only disputed pairs—to an independent third adjudicator (`AdjudicationRecord`, `adjudicator_id` distinct from both annotators). Agreed pairs do not trigger a third annotation and retain `adjudicator_id = None` (`resolution_source = "unanimous_independent"`).
   - Compute inter-annotator agreement (`ml/data/kappa.py`) reporting Cohen's kappa and Krippendorff's nominal alpha across both `three_class` (`present`, `absent`, `unknown`) and `resolved_binary` (`present`, `absent`) views over independent submissions only.
   - Record separate qualified expert review (`ExpertReviewRecord`) where available as governance; expert review never replaces independent double annotation.

---

## 4. Pilot Exit Criteria (Before Scaling Dataset Authoring)

1. Zero D2 schema (`ml/data/schemas.py`) or `validate_dataset()` (`ml/data/validate.py`) errors across all 20 conversations.
2. **Zero cross-partition template-family leakage** and **zero blocking exact-duplicate errors** (`LeakageSeverity.ERROR`, e.g., duplicate conversations/windows or exact cross-partition matches $\ge 20$ chars) in `detect_leakage()` (`ml/data/leakage.py`).
3. **Advisory leakage warnings reviewed and documented:** Any near-duplicate lexical warnings or `< 20`-char exact warnings (`LeakageSeverity.WARNING`) are reviewed and documented during pilot exit assessment rather than automatically treated as blocking errors.
4. Completed adjudication and `kappa.py` agreement report reviewed to identify any ambiguous guideline phrasing in `docs/annotation_guidelines.md`.
5. Explicit user sign-off obtained before expanding beyond the 20-conversation pilot or creating larger training datasets.
