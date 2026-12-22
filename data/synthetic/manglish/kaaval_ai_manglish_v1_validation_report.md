# Kaaval AI Manglish v1 — Final Validation Report

**Dataset validated:** `kaaval_ai_manglish_v1.jsonl` (100 conversations, 685 messages), plus the two combined supporting files.
**Status:** every record is `synthetic: true` and `review_status: "PENDING"`. **Nothing is native-speaker verified and nothing in this report claims training readiness.** These are structural and consistency checks; they cannot show that any script, gloss, normalization or label is linguistically correct.
**Instruction followed:** discrepancies are reported, not fixed. The three batch files were concatenated byte for byte and no record was edited.

## Result: 12 of 17 checks passed, 5 failed

Failed checks: 7, 11, 13, 14 and 16. All discrepancies behind them trace to individual records or conventions, listed below with where they come from. None affects the file's structure.

| # | Check | Result | Actual values |
|---|---|---|---|
| 1 | Valid JSON on every line | PASS | 100 of 100 lines parsed; 0 failures; blank lines: 0 |
| 2 | Exactly 100 unique conversation IDs, contiguous and in order | PASS | 100 conversations, 100 unique; sequence SYN_ANJ_0001–SYN_ANJ_0100 intact; batch blocks 10 / 25 / 65 = [10, 25, 65] |
| 3 | No duplicate message IDs; IDs follow <conversation_id>_M### | PASS | 685 messages, 685 unique; 0 format deviations; per batch [66, 210, 409] |
| 4 | No missing required fields or empty required values | PASS | 0 missing fields; 0 empty required values (malayalam_script and context may be empty by design) |
| 5 | Consistent schema and value sets across batches | PASS | distinct key orders: {'conv': 1, 'msg': 1, 'tok': 1}; fields with mixed value types: []; message labels {'MANGLISH': 511, 'MIXED': 76, 'ENGLISH': 49, 'MALAYALAM_SCRIPT': 30, 'OTHER': 19}; token languages {'MALAYALAM': 3023, 'ENGLISH': 1731, 'OTHER': 310}; speakers {'PERSON_A': 357, 'PERSON_B': 291, 'PERSON_C': 31, 'PERSON_D': 6} |
| 6 | Valid message counts (5–15 per conversation) | PASS | overall min 5, max 15; per batch (min,max) {1: (6, 8), 2: (6, 15), 3: (5, 15)}; distribution [(5, 19), (6, 27), (7, 31), (8, 13), (9, 4), (10, 3), (11, 1), (15, 2)] |
| 7 | Token references: token list matches original text; normalized tokens match normalized sentence; evidence references | **FAIL** | best-fitting tokenization rule per batch {1: 'R1', 2: 'R2', 3: 'R2'} (R1 = strip . , ! ? ; : " ( ) …; R2 = R1 plus apostrophe, used from batch 2). Original-text mismatches: 0 []; normalized-sentence mismatches: 2 ['SYN_ANJ_0001_M005', 'SYN_ANJ_0004_M006']; non-empty evidence_spans/stage_labels/conversation_labels/label_rationale: 0 (every evidence field is empty, so there are no evidence references to resolve) |
| 8 | Synthetic flags and PENDING status | PASS | 0 non-synthetic; 0 non-PENDING messages; 0 conversations lacking the not-verified quality flag |
| 9 | Valid timestamps | PASS | 0 invalid (integers, first = 0, non-decreasing) |
| 10 | No unintended change to original content | PASS | combined file is a byte-for-byte concatenation of the three batch files: True; every conversation object equals its source object: True; the ten source files still match their SHA-256 values recorded at the start of this task: True |
| 11 | Label conventions (structural rule in the language guidelines) hold in every batch | **FAIL** | rule violations per batch (batch 1 was labeled with an older percentage heuristic): {1: 15, 2: 0, 3: 0}; borderline warnings per batch: {1: 7, 2: 8, 3: 23} |
| 12 | Malayalam-script form (NFC, no ZWJ/ZWNJ, punctuation preserved, no unaccounted Latin) | PASS | problems per batch: none [] |
| 13 | Normalization convention: no dropped final u or formalised colloquial forms | **FAIL** | violations per batch: {1: 1} |
| 14 | Consistent token mapping across the whole dataset (script rendering; token → normalized; token language) | **FAIL** | 5 normalized tokens with more than one Malayalam-script rendering (documented homograph 'kondu' excluded); 3 original tokens normalized more than one way; 2 normalized tokens tagged with more than one token language |
| 15 | No duplicate or near-duplicate conversations | PASS | highest conversation similarity (word 3-gram Jaccard) over all 4,950 pairs: [(0.019, 'SYN_ANJ_0063', 'SYN_ANJ_0064'), (0.019, 'SYN_ANJ_0003', 'SYN_ANJ_0099'), (0.016, 'SYN_ANJ_0070', 'SYN_ANJ_0085')]; scenario_type values used more than once: none; normalized messages of 3+ tokens that occur more than once in the dataset: 0 (0 across batches) []; repeated messages under 3 tokens (placeholders, emoji, one-word replies): 3 |
| 16 | quality_flags references valid | **FAIL** | per-message flags by batch {1: 14, 2: 40, 3: 2}; 0 references to a nonexistent message or another conversation; 3 flags whose quoted Roman expression is absent from the flagged message but present in another message of the same conversation (possible misattribution): [('SYN_ANJ_0004_M001', 'NEEDS_MALAYALAM_SPEAKER_REVIEW', 'chechi', ['SYN_ANJ_0004_M005']), ('SYN_ANJ_0009_M003', 'NEEDS_MALAYALAM_SPEAKER_REVIEW', 'pwoli', ['SYN_ANJ_0009_M004']), ('SYN_ANJ_0010_M007', 'NEEDS_MALAYALAM_SPEAKER_REVIEW', 'kondu varaam', ['SYN_ANJ_0010_M008'])]; 11 further flags quote an interpretation, gloss or suffix that is not expected to appear verbatim: ['SYN_ANJ_0002_M001', 'SYN_ANJ_0007_M001', 'SYN_ANJ_0007_M005', 'SYN_ANJ_0009_M005', 'SYN_ANJ_0010_M005', 'SYN_ANJ_0013_M008', 'SYN_ANJ_0015_M003', 'SYN_ANJ_0019_M002', 'SYN_ANJ_0022_M006', 'SYN_ANJ_0027_M005', 'SYN_ANJ_0035_M014'] |
| 17 | Supporting files: every source-message reference resolves against the combined JSONL | PASS | 0 unresolved references or absent tokens; 0 entries pointing at a message from a different batch than their source_batch |

**Check refinements made during this run (checks, not data):** the forbidden-form list in check 13 initially contained one term that is not a convention violation (`aavumo`), and check 16 initially ignored the script field and suffix hyphens. Both were corrected before the results above, so the figures reported here are from the corrected checks.

## Discrepancy catalogue

Classification: **error** = contradicts a rule that existed when the record was written; **convention** = contradicts a rule adopted later; **question** = needs a decision or native review; **warning** = borderline, no rule broken. "Confidence" is confidence that the stated discrepancy is real, not that any proposed remedy is right.

| ID | File and record(s) | Actual value | Rule or expectation | Class | Confidence and evidence |
|---|---|---|---|---|---|
| D-01 | `kaaval_ai_manglish_v1.jsonl`, `SYN_ANJ_0001_M005` (batch 1) | `normalized_manglish` ends `…njan wait cheyyam`; the token `cheyyam` has `normalized_token` `cheyyaam` | normalized sentence tokens must equal the token `normalized_token` list; long-vowel convention | error (pre-existing, earlier audit N-01) | High: reproduced by check 7 |
| D-02 | `SYN_ANJ_0004_M006` (batch 1) | sentence `…athu kettappo thanne…`; token `kettappo` has `normalized_token` `kettappol` | same rule; colloquial `-o` forms kept (N7) | error (pre-existing, N-02) | High: checks 7 and 13 |
| D-03 | batch 1: 0001_M006, 0002_M007, 0003_M002, 0003_M007, 0004_M004, 0005_M003, 0005_M007, 0008_M002, 0008_M003, 0008_M004, 0008_M005, 0009_M005, 0009_M006, 0010_M006, 0010_M007 | 15 of the 22 MIXED messages have no multi-word English constituent (English run of 1) | structural MIXED rule adopted after batch 1 (language guidelines §3) | convention | High that they fail the current rule; batch 1 used an older percentage heuristic |
| D-04 | script rendering of `appo` / `eppo` | batch 1: `അപ്പോ` / `എപ്പോ`; batches 2–3: `അപ്പോൾ` / `എപ്പോൾ` | standard orthography in `malayalam_script` (adopted from batch 2) | convention | High: check 14 |
| D-05 | script rendering of `athe` | batch 1 uses both `അതേ` and `അതെ`; batches 2–3 use `അതെ` only | one rendering per sense | question (earlier N-04) | High on the facts; correct choice unverified |
| D-06 | script rendering of `ha` (batch 1) | `ഹാ` (interjection) and `ഹ` (laughter) share one normalized token | one rendering per sense | question (N-05) | High |
| D-07 | `pani` | batch 1 `പനി` (fever, `SYN_ANJ_0007_M004`); batch 2 `പണി` (work, `SYN_ANJ_0031_M004`) | homograph in Roman spelling; documented as UNC2-06 | question | High |
| D-08 | normalization drift across batches | batch 2: `aarannu` → `aaraanennu` (1 msg: 0022_M001); batch 3: `aarannu` → `aaraanu` (1 msg: 0059_M004). batch 1: `cheyyamo` → `cheyyamo` (1 msg: 0003_M006); batch 2: `cheyyamo` → `cheyyaamo` (2 msg: 0017_M001, 0027_M001); batch 3: `cheyyamo` → `cheyyaamo` (1 msg: 0088_M001). batch 2: `entha` → `enthaa` (1 msg: 0016_M001); batch 3: `entha` → `entha` (2 msg: 0051_M002, 0075_M001) | one original token → one normalized token unless flagged | convention | High on the facts; which form is canonical was not specified for these cases |
| D-09 | token language of one string | `enna`: MALAYALAM in batch 1 (`SYN_ANJ_0002_M003`), OTHER in batch 3 (Tamil line, conversation 0097). `per`: ENGLISH and MALAYALAM inside batch 3 (`SYN_ANJ_0090_M004` vs `SYN_ANJ_0090_M005`) | token language per usage | question | High; both are intentional but the same Roman strings carry different tags |
| D-10 | misattributed quality-flag pointers (batch 1) | `SYN_ANJ_0004_M001` flags `chechi`, which occurs in `SYN_ANJ_0004_M005`; `SYN_ANJ_0009_M003` flags `pwoli`, which occurs in `SYN_ANJ_0009_M004`; `SYN_ANJ_0010_M007` flags `kondu varaam`, which occurs in `SYN_ANJ_0010_M008` | a flag should name the message that contains the quoted expression | error | High: the quoted Roman expression is absent from the flagged message and present in the named one. The correct target is not changed here. |
| D-11 | borderline label cases | batch 1: 7, batch 2: 8, batch 3: 23 (MANGLISH with an English run of 3, or MIXED with a run of 2) | none broken | warning | High on counts; label judgment is for review |
| D-12 | repeated short messages | 3 distinct normalized messages under 3 tokens occur more than once (placeholders, emoji, one-word replies); 0 messages of 3+ tokens occur more than once, 0 of them across batches | no exact duplicates of 3+-token messages across batches expected | warning | High |

## Supporting files

| Observation | Detail | Class |
|---|---|---|
| Raw pilot files | `spelling_variations_in_sample.json` and `uncertain_expressions.json` use an incompatible schema and were not merged. All 25 variant pairs and all 14 issue texts are located in the reviewed batch-1 file (the issue texts verbatim as `original_issue_text`). | documented |
| Compatible sections merged | `spelling_variations` (3 batches, 147 entries) and uncertain entries (68, unique IDs `UNC-`, `UNC2-`, `UNC3-`). Added field: `source_batch` only. | done |
| Sections kept apart | `abbreviations` (batch 1) vs `abbreviations_preserved` (batches 2–3) have different field sets; `case_normalizations` (batches 2–3), `script_romanizations`, `informal_slang`, `reclassified_original_entries` (batch 1). | documented |
| `variation_type` vocabulary | batch 1 uses a different set of values from batches 2–3; not harmonised | question |
| References | all source-message references resolve against the combined JSONL; 0 entries point at a message from another batch | passed (check 17) |
| Own metadata counts | each source file's own counts match its actual lists: 0 mismatches | passed |
| `Dec` and `UTC` entries (batch 3) | list 2 of 3 and 1 of 2 occurrences; `SYN_ANJ_0100_M012` and `SYN_ANJ_0060_M006` are missing | warning |
| Partial reference lists | batch 2–3 uncertain entries list a capped subset of occurrences by design (their own disclaimers) | documented |
| Cross-batch overlap | 22 spelling pairs occur in more than one batch and are kept as separate per-batch entries | documented |
| Status fields | every supporting entry is `synthetic: true` and `review_status: "PENDING"` (checked: spelling True, uncertain True) | passed |

## Not verified

Linguistic correctness of any script, normalization, gloss, label or meaning; plausibility or frequency of any spelling variant; whether the human review of batch 3 covered anything beyond the seven approved corrections; the correctness of any of the 68 uncertain-expression meanings (model-authored hypotheses).

## Source and output files

Source files at the start and end of this task:

| File | SHA-256 (first 16) | Status |
|---|---|---|
| `manglish_sample_batch_10.jsonl` | `e24fcaba42c66a25…` | unchanged |
| `manglish_sample_batch_25.jsonl` | `565522a73ef51005…` | unchanged |
| `manglish_sample_batch_65.jsonl` | `4d69baa8ab0fc93e…` | unchanged |
| `spelling_variations_in_sample.json` | `e74e8d7c85732fc9…` | unchanged |
| `uncertain_expressions.json` | `d68615fcd9b16fa8…` | unchanged |
| `manglish_spelling_variations_reviewed.json` | `be446158109f6b0b…` | unchanged |
| `batch_2_spelling_variations.json` | `394fad17e6902dcd…` | unchanged |
| `batch_2_uncertain_expressions.json` | `63ebda9bec61cf57…` | unchanged |
| `manglish_batch3_spelling_variations.json` | `df11c22e2f6d8a94…` | unchanged |
| `manglish_batch3_uncertain_expressions.json` | `fe30a38e102987d4…` | unchanged |

Outputs: `kaaval_ai_manglish_v1.jsonl` `aa1a3d8afedf95fe…`; `kaaval_ai_manglish_v1_spelling_variations.json` `db9dd92eeee5fb49…`; `kaaval_ai_manglish_v1_uncertain_expressions.json` `47cff751e40d623e…`.
