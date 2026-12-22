# Kaaval AI Manglish v1 — Unresolved Issues and Deferred Metadata

**Scope:** open items for `kaaval_ai_manglish_v1.jsonl` and its two combined supporting files. Nothing was fixed during integration. All records remain `synthetic` and `PENDING`; nothing is native-speaker verified, and nothing here asserts training readiness.
**Status labels:** **verified now** = reproduced in this integration run; **carried forward** = reported in an earlier audit or change log and not re-checked in this run.

## A. Discrepancies found by the final validation (all verified now)

Full records and evidence are in `kaaval_ai_manglish_v1_validation_report.md` (D-01 to D-12).

| ID | Item | Decision or action needed |
|---|---|---|
| D-01, D-02 | Batch 1 normalization mismatches: `SYN_ANJ_0001_M005` (`cheyyam` vs `cheyyaam`) and `SYN_ANJ_0004_M006` (`kettappo` vs `kettappol`) | Decide which form is canonical and whether to correct batch 1 |
| D-03 | 15 of batch 1's 22 MIXED messages fail the structural MIXED rule | Relabel, keep with a documented exception, or exclude from MIXED statistics |
| D-04 to D-06 | Script rendering differences: `appo`/`eppo` (batch 1 vs 2–3), `athe` (two forms in batch 1), `ha` (interjection vs laughter) | Fix a single rendering per word and sense |
| D-07, D-09 | Homographs share one Roman string: `pani` (fever/work), `enna` (Malayalam/Tamil), `per` (English/people) | Accept as documented, or add a convention for homograph tagging |
| D-08 | Normalization drift across batches: `aarannu`, `cheyyamo`, `entha` | Choose canonical forms |
| D-10 | Three batch 1 quality-flag pointers name the wrong message (`SYN_ANJ_0004_M001`, `0009_M003`, `0010_M007`) | Decide the correct target messages; none was changed |
| D-11, D-12 | Borderline label cases (batch 1: 7, batch 2: 8, batch 3: 23) and repeated short messages | Label review |

## B. Carried-forward and partly re-verified items

| Item | Detail | Status |
|---|---|---|
| Token-language policy in batch 1 | `raitha` (`SYN_ANJ_0002_M005`), `Amazon` (`0006_M001`) and `Infopark` (`0009_M006`) are tagged ENGLISH, while the confirmed policy treats Malayalam words in Latin letters as MALAYALAM and names/places as OTHER | verified now |
| Abbreviation rendering by batch | batch 1 transliterates `pls`, `tmrw`, `ppt`, `min`, `congrats` in script (പ്ലീസ്, ടുമോറോ, പിപിടി, മിനിറ്റ്, കൺഗ്രാറ്റ്സ്); batches 2–3 keep `pls`, `min`, `congrats` in Latin, as decided | verified now |
| `adutha` vs `aduttha` | batch 3 `SYN_ANJ_0065_M002` uses `adutha` (per the review); batch 2 uses `aduttha` (`SYN_ANJ_0019_M001`, `SYN_ANJ_0026_M001`) for the same word | verified now |
| Loanwords translated rather than transliterated in batch 3 script | `milk`→പാൽ (`0038_M003`), `months`→മാസം (`0039_M001`, `0039_M003`, `0073_M003`, `0073_M004`, `0084_M001`), `saturday`→ശനിയാഴ്ച (`0039_M007`), `monday`→തിങ്കളാഴ്ച (`0050_M006`) | carried forward; `0038_M003`, `0039_M001`, `0039_M007`, `0050_M006` re-seen now |
| Inconsistent transliteration within batch 3 | `wait` (വെയിറ്റ് token vs വെയ്റ്റ് script, `0036_M003`); `monday` (മൺഡേ vs മണ്ഡേ, `0091_M003`) | carried forward |
| `kondu` / `vannu` script forms | `കൊണ്ടു` vs `കൊണ്ട്` (`SYN_ANJ_0037_M005`); `വന്നു` vs `വന്ന്` (`0053_M005`) | carried forward |
| `athe` in `SYN_ANJ_0099_M005` | written `അതെ` for the sense "same", where `അതേ` may be correct | verified now (`അതെ` present); correctness unverified |
| `ഇന്റെ` for token `inte` (`SYN_ANJ_0095_M005`) | standalone script form chosen by me, not specified in the review | carried forward |
| Possible same pattern as a batch 3 correction | `SYN_ANJ_0074_M004`: `aarkku` in "food aarkku?" | verified now (token present); whether it is an error is unknown |
| Abbreviation entries incomplete | `Dec` and `UTC` (batch 3) omit occurrences in ENGLISH-labeled messages (`SYN_ANJ_0100_M012`, `SYN_ANJ_0060_M006`) | verified now |
| Uncertain-expression reference lists are partial | batches 2–3 list a capped subset of occurrences by design | documented in the source files |
| Sparse per-message quality flags | batch 1: 14, batch 2: 40, batch 3: 2; most uncertain messages are covered only by the uncertain-expression files | verified now |
| Auto-generated context in batch 3 | 19 messages carry a generic "short reply" context note, not an interpretation-specific one | carried forward |
| Hindi and Tamil examples | batch 3 conversation `SYN_ANJ_0097` is OTHER and unverified by speakers of those languages (UNC3-21) | carried forward |
| Malayalam-script token mismatches | 364 of 4134 Malayalam-script tokens are not verbatim in their sentence script (mostly suffix joining and sandhi; some genuine differences listed in the earlier audit) | verified now (counts); classification carried forward |
| Meanings in uncertain files | all 68 entries are model-authored hypotheses; native-speaker review is flagged for 64, owner decisions for 17 | verified now |
| Spelling variants | all authored, none observed; plausibility unverified | documented |
| Superseded raw pilot files | `spelling_variations_in_sample.json` and `uncertain_expressions.json` are incompatible with the later schema and kept separate; the reviewed batch-1 file is the structured source | documented |
| Pilot entry type | batch 1 `UNC-03` is marked as a misattributed, non-lexical entry | documented in the entry |

## C. Deferred metadata items (not created here; no new content was introduced)

1. **No batch or source field in the JSONL.** Batch membership is derivable only from ID ranges (0001–0010, 0011–0035, 0036–0100); adding a field would change the schema.
2. **No dataset-level manifest inside the data:** no version string, creation date, tool versions, or checksums beyond those in the reports.
3. **No reviewer or verification metadata.** The batch 3 human review is reflected only in its change log and corrected values; no per-record reviewer, date or decision field exists, and `review_status` stays `PENDING`.
4. **No harmonised guideline set.** Spelling, language, generation and final-conventions documents exist as separate files from different stages; batch 1 predates several of their rules.
5. **No controlled vocabularies:** `english_meaning` is free text, and `variation_type` differs between batch 1 and batches 2–3.
6. **Token-schema decisions deferred:** no token-level `MIXED` label and no representation of attached English-stem + Malayalam-suffix words.
7. **No transliteration glossary** for English loanwords or abbreviations in Malayalam script.
8. **No train/validation/test split, licence statement, or intended-use statement.**
9. **No inter-annotator or native-speaker agreement data.**

## D. Decisions requested from the project owner

1. Whether to correct the batch 1 items in D-01, D-02, D-03 and D-10, or keep batch 1 as the pilot record with documented exceptions.
2. One script rendering and one normalized form for the words in D-04 to D-08.
3. A convention for homograph tagging (D-07, D-09).
4. Whether translated loanwords in batch 3 scripts stay as authored.
5. Which of the deferred metadata items in section C should be added before any further use.
