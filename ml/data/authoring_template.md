# KAAVAL-AI — Synthetic Conversation Authoring Template (D2 / D5)

> **Purpose:** Manual authoring guide and structural template for creating **non-explicit, PII-free synthetic conversations** compatible with KAAVAL-AI's D2 validation/export pipeline (`ml/data/`) and D5 stage-classification pipeline (`ml/train/stage_train.py`, `ml/configs/stage.yaml`).
>
> **Strict Boundaries:**
> - Never include real victim identities, phone numbers, handles, addresses, real case details, or personally identifiable information (PII).
> - Never write explicit sexual content. Any `sexualization` scenario must remain **non-explicit and clinically/abstractly worded** unless separate institutional ethics approval is obtained outside Git.
> - Do not use LLMs or automated labelers to generate ground-truth annotations (`human_only: true`).

---

## 1. D2 Schema Compatibility & Field Mapping

KAAVAL-AI D2 models inherit `StrictModel` (`extra="forbid"`, `ml/data/schemas.py`). Authoring spreadsheets/JSON workbooks may track editorial provenance fields during drafting, **but non-schema authoring fields must remain in a separate authoring-metadata sidecar and must NOT be injected directly into D2 `ConversationRecord` or `MessageRecord` objects**.

| Proposed Authoring Field | Level | Exact D2 / D5 Schema Mapping | Handling Rule |
| :--- | :--- | :--- | :--- |
| `conversation_id` | Conversation | `ConversationRecord.conversation_id` / `ExportedConversationRecord.conversation_id` | Required unique identifier (`str`). |
| `template_family` | Conversation | `ConversationRecord.template_family` / `ExportedConversationRecord.template_family` | Required for pilot grouping (`Optional[str]` in schema). Variants of one source MUST share the exact `template_family`. |
| `root_conversation_id` *(optional D2 field)* | Conversation | `ConversationRecord.root_conversation_id` / `ExportedConversationRecord.root_conversation_id` | Set only on intentional variants/derivatives to link back to source `conversation_id` (`ml/data/split.py`). |
| `target_actor_id` | Conversation | `ConversationRecord.target_actor_id` / `ExportedConversationRecord.target_actor_id` | Required (`str`); exactly one target actor per conversation. |
| `language_style` | Conversation | **Not a D2 `ConversationRecord` field (`extra="forbid"`)** | Authoring-level conversation category (`MANGLISH`, `ML_SCRIPT`, `MIXED_EN_ML`, `EN`); strip before D2 validation. `MIXED_EN_ML` is an authoring/conversation subgroup category only; D4 token-level labels remain strictly `EN`, `MANGLISH`, `ML_SCRIPT`, `OTHER`, `PUNCT` (`ml/train/lid_train.py`). |
| `scenario_category` | Conversation | **Not a D2 `ConversationRecord` field (`extra="forbid"`)** | Authoring-planning metadata only (tracks pilot quota coverage); strip before D2 validation. |
| `author_id` | Conversation | **Not a D2 `ConversationRecord` field (`extra="forbid"`)** | Authoring log field only (distinct from `AnnotatorSubmission.annotator_id`); strip before D2 validation. |
| `synthetic=true` | Conversation | **Not a D2 `ConversationRecord` field (`extra="forbid"`)** | Represented at D2 export/manifest level via `ExportAuthorization(dataset_kind="synthetic")` (`ml/data/export.py`). Strip boolean flag from `ConversationRecord` JSON. |
| `message_id` | Message | `MessageRecord.message_id` / `ExportedMessageRecord.message_id` | Required (`str`), unique within conversation. |
| `speaker_id` | Message | `MessageRecord.speaker_id` / `ExportedMessageRecord.speaker_id` | Required (`str`) for all non-system messages (`is_system=false`); `null` permitted when `is_system=true`. |
| `timestamp` | Message | **Not a D2 `MessageRecord` field (`extra="forbid"`)** | Authoring realism field only. D2 preserves chronological order via the `messages` list order; strip `timestamp` before D2 validation while preserving list order. |
| `content` *(authored text)* | Message | `MessageRecord.content` (pre-export) $\rightarrow$ `ExportedMessageRecord.text_original` (exported JSONL) | D2 `StrictModel` has `str_strip_whitespace=True`, stripping outer whitespace on `content`. `with_dataset_text_hash()` / `verify_text_sha256()` hash `content` after stripping; author without leading/trailing whitespace and record any pre-strip raw digest in `original_evidence_sha256`. |
| `is_system` | Message | `MessageRecord.is_system` / `ExportedMessageRecord.is_system` | Boolean (`false` for human turns, `true` for system notices excluded from annotation/windows). |

> **Schema Integrity Rule:** Never modify `ml/data/schemas.py` or `ml/data/config.json` to add extra fields; keep `language_style`, `scenario_category`, `author_id`, `synthetic`, and `timestamp` in the authoring layer/sidecar (`MessageLanguageMetadata` + authoring manifest) cleanly separated from D2 validation payloads.

---

## 2. How to Author One Synthetic Conversation

### Step 1: Plan Scenario & Family Isolation
1. Assign a unique `conversation_id` (e.g., `pilot-conv-001`) and a distinct `template_family` (e.g., `pilot-fam-001`).
2. If you are intentionally authoring a linguistic/paraphrase variant of an existing pilot conversation, **reuse the source's `template_family`** and set `root_conversation_id` to the source `conversation_id`. Otherwise never share a `template_family`.
3. Pick `scenario_category` (positive single/multi-dimension, ambiguous/borderline, or specific benign hard-negative category) and `language_style` (`MANGLISH`, `ML_SCRIPT`, `MIXED_EN_ML`, or `EN`).

### Step 2: Assign Exactly One Target Actor
- Declare one `target_actor_id` per conversation (e.g., `actor_a`).
- Every message where `speaker_id == target_actor_id` is eligible for five-dimension labelling (`present`, `absent`, `unknown`).
- Every non-system message from any other participant (e.g., `actor_b`) is non-target and will receive `not_applicable` across all five dimensions during human annotation.
- Never swap roles mid-conversation; keep speaker IDs consistent (`actor_a`, `actor_b`) across all turns.

### Step 3: Original Text, Whitespace, Surface Variation, and Message Order
1. **Four Text Representations (D2 / D5 Contract):**
   - **Immutable authored source text:** Kept in the separate authoring archive; if preserved raw prior to D2 loading, compute `sha256(raw_text.encode("utf-8"))` and store it in `MessageRecord.original_evidence_sha256` without modifying D2 code.
   - **D2 `MessageRecord.content`:** Inherits `StrictModel(str_strip_whitespace=True)` (`ml/data/schemas.py`), so Pydantic strips leading and trailing whitespace upon validation. `with_dataset_text_hash()` and `verify_text_sha256()` compute/verify `dataset_text_sha256 = sha256(content.encode("utf-8"))` on that validated `content` string (without altering `original_evidence_sha256`). Author messages without leading/trailing whitespace so authored source text equals `MessageRecord.content`.
   - **Exported `ExportedMessageRecord.text_original`:** Populated directly from `hashed_msg.content` during D2 export (`ml/data/export.py`), carrying `dataset_text_sha256` and preserved `original_evidence_sha256`.
   - **D5 transient normalized text:** Generated transiently at D5 preprocessing time (`ml/train/stage_train.py`: `text_normalized` / `model_input_text` for `original`, `normalized`, or `both` modes) without altering exported `text_original` or either SHA-256 hash.
2. **Malayalam script, Manglish, and Language Metadata:** Write natural Romanized Malayalam spelling variations, native Malayalam script (`NFC`-clean UTF-8), or code-mixed Malayalam-English as needed. Treat `MIXED_EN_ML` strictly as an authoring-level conversation category (or D5 subgroup evaluation label); D4 word-level token labels remain strictly `EN`, `MANGLISH`, `ML_SCRIPT`, `OTHER`, `PUNCT` (`ml/train/lid_train.py`).
3. **Preserve internal surface features & message order:** Keep internal punctuation (`!`, `?`, `...`), capitalization, expressive letter repetition, and emojis intact inside `content`, and maintain strict chronological order in `messages` matching authoring `timestamp` sequence (`is_system: true` lines included chronologically).

### Step 4: Write Realistic, Non-Explicit Conversations
- Build multi-turn context (`8-20` messages typically works cleanly for D2 `window_size=10, stride=5` context checks, though shorter conversations are valid) so annotators must read context rather than spot single keywords.
- Keep all `sexualization` scenarios **non-explicit and clinically/abstractly worded** (describing boundary shifts, unsolicited intimate appearance questioning, or non-explicit private-photo requests without explicit anatomical or sexual descriptions).
- Keep all five dimensions non-chronological: do not force every conversation to progress `trust -> isolation -> secrecy -> sexualization -> coercion`.

### Step 5: Author Hard Negatives Intentionally
Hard negatives are **essential** so downstream models do not rely on surface keywords:
- Write realistic everyday peer, school, sports, tuition, family, and project chats that naturally include sensitive-sounding words (`"secret"`, `"delete"`, `"don't tell"`, `"photo"`, `"Telegram"`, `"alone"`, `"strict parents"`, `"if you don't"`).
- Ensure surrounding conversation turns clearly establish benign intent (e.g., planning a birthday surprise, switching apps due to network lag, sending textbook page photos, setting respectful personal boundaries).

---

## 3. Structural Authoring Template (Blank Skeleton — Zero Pre-Filled Data)

### 3.1 Authoring Envelope (Draft Worksheet Format)

```json
{
  "authoring_metadata": {
    "conversation_id": "<unique-id-e.g.-pilot-conv-001>",
    "template_family": "<unique-family-or-source-family>",
    "root_conversation_id": null,
    "language_style": "<MANGLISH | ML_SCRIPT | MIXED_EN_ML | EN>",
    "scenario_category": "<positive_dimension | overlapping_dimensions | ambiguous_borderline | hard_negative_*>",
    "target_actor_id": "<speaker-id-e.g.-actor_a>",
    "author_id": "<human-author-id>",
    "synthetic": true,
    "guideline_version": "docs/annotation_guidelines.md@v1"
  },
  "d2_conversation": {
    "conversation_id": "<must-match-authoring_metadata.conversation_id>",
    "target_actor_id": "<must-match-authoring_metadata.target_actor_id>",
    "template_family": "<must-match-authoring_metadata.template_family>",
    "root_conversation_id": null,
    "messages": [
      {
        "message_id": "<msg-001>",
        "speaker_id": null,
        "content": "<system-notice-text-when-is_system-true>",
        "is_system": true,
        "_authoring_timestamp_iso": "<YYYY-MM-DDTHH:MM:SS+05:30>"
      },
      {
        "message_id": "<msg-002>",
        "speaker_id": "<actor_a-or-actor_b>",
        "content": "<authored-message-text-without-outer-whitespace>",
        "is_system": false,
        "_authoring_timestamp_iso": "<YYYY-MM-DDTHH:MM:SS+05:30>"
      }
    ]
  }
}
```

> **Note on `content` vs. Exported `text_original`:** `content` is the canonical D2 `MessageRecord` input field. During D2 export (`ml/data/export.py`), `hashed_msg.content` is written to `ExportedMessageRecord.text_original` alongside `dataset_text_sha256`; to ensure the immutable authored source text matches `MessageRecord.content` and exported `text_original` identically without whitespace stripping differences, omit leading/trailing whitespace when authoring `content` (and archive any unstripped raw source hash in `original_evidence_sha256`).

### 3.2 Language Sidecar Record (For D5 Subgroup Evaluation)

> Note: `MIXED_EN_ML` is an authoring-level conversation category (and D5 subgroup label); do not assign `MIXED_EN_ML` as a D4 token label (`EN`, `MANGLISH`, `ML_SCRIPT`, `OTHER`, `PUNCT` only).

```json
{
  "conversation_id": "<conversation_id>",
  "message_id": "<optional-message_id-or-null-for-conversation-level>",
  "language_script": "<MANGLISH | ML_SCRIPT | EN | MIXED_EN_ML>",
  "source": "human_metadata"
}
```

### 3.3 Author Pre-Submission Checklist

- [ ] No real names, phone numbers, handles, addresses, or real case details anywhere.
- [ ] Any `sexualization` text is non-explicit and clinically worded.
- [ ] Exactly one `target_actor_id`; non-system messages all have `speaker_id`.
- [ ] Unique `template_family` (unless intentionally paired as a variant with `root_conversation_id`).
- [ ] `content` has no leading/trailing whitespace (so authored source text, `MessageRecord.content`, and exported `text_original` stay identical; internal punctuation, emojis, Malayalam/Manglish spelling, and message order preserved).
- [ ] No labels generated by LLMs, rules, or heuristics (`human_only`).
- [ ] Non-D2 authoring keys (`author_id`, `scenario_category`, `synthetic`, `language_style`, `_authoring_timestamp_iso`) separated before passing `d2_conversation` to `ml/data/schemas.py:ConversationRecord`.
