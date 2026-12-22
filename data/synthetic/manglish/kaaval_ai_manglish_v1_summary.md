# Kaaval AI Manglish v1 — Dataset Summary

**File:** `kaaval_ai_manglish_v1.jsonl` — **100 conversations, 685 messages, 5,064 tokens**, in three batch blocks (conversations 0001–0010, 0011–0035, 0036–0100) in their original order.
**Status:** all synthetic, all `PENDING`. Nothing is native-speaker verified. This summary describes counts; it does not assert quality or training readiness.
**Provenance:** the file is a byte-for-byte concatenation of `manglish_sample_batch_10.jsonl`, `manglish_sample_batch_25.jsonl` and the post-review `manglish_sample_batch_65.jsonl`. No batch file was modified.

## Counts by batch

| | Batch 1 | Batch 2 | Batch 3 | Combined |
|---|---|---|---|---|
| Conversations | 10 | 25 | 65 | 100 |
| Messages | 66 | 210 | 409 | 685 |
| Tokens | 371 | 1618 | 3075 | 5064 |
| Distinct scenario types | 10 | 25 | 65 | 100 |
| Messages with `context` filled | 10 | 42 | 37 | 89 |
| Per-message quality flags (conversations flagged) | 14 (8) | 40 (22) | 2 (1) | 56 (31) |
| Messages with empty `malayalam_script` (ENGLISH/OTHER) | 2 | 26 | 40 | 68 |

Batch 3 `context` includes 19 generic auto-generated notes for very short replies.

## Message label distribution

| | MANGLISH | MIXED | ENGLISH | MALAYALAM_SCRIPT | OTHER |
|---|---|---|---|---|---|
| Batch 1 (66) | 41 (62.1%) | 22 (33.3%) | 2 (3.0%) | 1 (1.5%) | 0 (0.0%) |
| Batch 2 (210) | 152 (72.4%) | 14 (6.7%) | 21 (10.0%) | 18 (8.6%) | 5 (2.4%) |
| Batch 3 (409) | 318 (77.8%) | 40 (9.8%) | 26 (6.4%) | 11 (2.7%) | 14 (3.4%) |
| **Combined (685)** | 511 (74.6%) | 76 (11.1%) | 49 (7.2%) | 30 (4.4%) | 19 (2.8%) |

Caveat on MIXED: batch 1 labeled MIXED with an older percentage heuristic, and 15 of its 22 MIXED messages do not meet the structural rule used from batch 2 onward (see the validation report, D-03). Under the structural rule the combined MIXED count would be lower than 76; no label was changed.

## Token language distribution

| | MALAYALAM | ENGLISH | OTHER |
|---|---|---|---|
| Batch 1 | 253 (68.2%) | 92 (24.8%) | 26 (7.0%) |
| Batch 2 | 970 (60.0%) | 567 (35.0%) | 81 (5.0%) |
| Batch 3 | 1800 (58.5%) | 1072 (34.9%) | 203 (6.6%) |
| **Combined** | 3023 (59.7%) | 1731 (34.2%) | 310 (6.1%) |

## Message length

| | Tokens per message (min / max / mean) | 1–3 | 4–8 | 9–15 | 16+ |
|---|---|---|---|---|---|
| Batch 1 | 1 / 10 / 5.62 | 10 (15.2%) | 50 (75.8%) | 6 (9.1%) | 0 (0.0%) |
| Batch 2 | 1 / 18 / 7.7 | 17 (8.1%) | 115 (54.8%) | 77 (36.7%) | 1 (0.5%) |
| Batch 3 | 1 / 19 / 7.52 | 35 (8.6%) | 234 (57.2%) | 138 (33.7%) | 2 (0.5%) |
| **Combined** | 1 / 19 / 7.39 | 62 (9.1%) | 399 (58.2%) | 221 (32.3%) | 3 (0.4%) |

Messages per conversation (messages: conversations). Batch 1 — 6: 5, 7: 4, 8: 1. Batch 2 — 6: 2, 7: 6, 8: 8, 9: 4, 10: 3, 11: 1, 15: 1. Batch 3 — 5: 19, 6: 20, 7: 21, 8: 4, 15: 1. **Combined — 5: 19, 6: 27, 7: 31, 8: 13, 9: 4, 10: 3, 11: 1, 15: 2.**

Speakers (combined): PERSON_A 357, PERSON_B 291, PERSON_C 31, PERSON_D 6.

## Spelling and script measurements

| | Batch 1 | Batch 2 | Batch 3 | Combined |
|---|---|---|---|---|
| MANGLISH/MIXED messages with a non-canonical Malayalam spelling | 25 of 63 | 58 of 166 | 112 of 358 | 195 of 587 |
| Malayalam-script tokens not verbatim in the sentence script (suffix joining, sandhi, or genuine differences) | 25 of 338 | 127 of 1306 | 212 of 2490 | 364 of 4134 (8.8%) |

## Supporting files (consolidated)

**`kaaval_ai_manglish_v1_spelling_variations.json`** — spelling variants 147 (batch 1: 19, batch 2: 57, batch 3: 71); case-only normalizations 12 (batches 2–3); abbreviations 7 (batch 1) and 22 preserved (batches 2–3); script romanizations 4, informal slang 10, reclassified original entries 7 (all batch 1). Variation types by batch (not harmonised across batches): batch 1 {'LONG_VOWEL_MARKING': 9, 'ELONGATION': 1, 'MISSING_GEMINATION': 1, 'FINAL_VOWEL_OMISSION': 5, 'CONSONANT_SUBSTITUTION': 1, 'COMBINED_LONG_VOWEL_AND_FINAL_VOWEL': 1, 'DIPHTHONG_SPELLING': 1}; batch 2 {'VOWEL_LENGTH_VARIANT': 44, 'FINAL_VOWEL_OMISSION': 6, 'OTHER_PHONETIC_VARIANT': 4, 'MISSING_GEMINATION': 3}; batch 3 {'VOWEL_LENGTH_VARIANT': 34, 'FINAL_VOWEL_OMISSION': 9, 'OTHER_PHONETIC_VARIANT': 17, 'ELONGATION': 4, 'MISSING_GEMINATION': 7}. Every variant is authored, not observed; no frequency is claimed.

**`kaaval_ai_manglish_v1_uncertain_expressions.json`** — 68 entries (batch 1: 19, batch 2: 26, batch 3: 23). Priorities — batch 1 {'MEDIUM': 8, 'HIGH': 6, 'LOW': 5}, batch 2 {'HIGH': 6, 'MEDIUM': 17, 'LOW': 3}, batch 3 {'HIGH': 6, 'MEDIUM': 14, 'LOW': 3}. Native-speaker review is flagged as required for 64 entries; an owner decision is flagged for 17 (batch 1: 8, batch 2: 4, batch 3: 5). All meanings are model-authored hypotheses.

## Reading notes

- Counts of variants, flags and uncertain entries reflect what each batch's author recorded, not what a reviewer would find. Batch 3 has far fewer per-message quality flags than batch 2 (2 vs 40), so flag counts are not comparable across batches.
- Batch membership is derivable from the ID ranges; the JSONL has no batch field.
- See `kaaval_ai_manglish_v1_unresolved_issues.md` for open items and `kaaval_ai_manglish_v1_validation_report.md` for validation results.
