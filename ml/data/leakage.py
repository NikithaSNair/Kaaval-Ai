"""Cross-partition leakage detection for KAAVAL-AI D2 datasets."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from difflib import SequenceMatcher
from enum import Enum
import hashlib
import json
import math
import re
from typing import Any, Mapping, Optional, Sequence
import unicodedata

from .schemas import (
    ConversationRecord,
    MessageRecord,
    StrictModel,
    build_message_windows,
    compute_text_sha256,
)
from .split import PARTITIONS, build_conversation_groups
from .validate import load_config, validate_root_integrity


_TOKEN_RE = re.compile(r"\w+", flags=re.UNICODE)

DEFAULT_LIMITATIONS = [
    (
        "Lexical near-duplicate checks use normalized word n-gram Jaccard "
        "similarity and difflib.SequenceMatcher only; they do not detect "
        "semantic paraphrases or cross-lingual (English/Malayalam/Manglish) "
        "equivalence."
    ),
    (
        "Cross-partition raw message_id overlap without corroborating content "
        "or original_evidence_sha256 provenance is not treated as leakage "
        "because message_id uniqueness is conversation-scoped."
    ),
]


class LeakageSeverity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


class LeakageFinding(StrictModel):
    rule_id: str
    severity: LeakageSeverity
    partitions: list[str]
    conversation_ids: list[str]
    message_ids: list[str]
    detail: str
    similarity_score: Optional[float] = None


class LeakageReport(StrictModel):
    passed: bool
    error_count: int
    warning_count: int
    findings: list[LeakageFinding]
    checked_conversations: int
    checked_windows: int
    limitations: list[str]


def _resolve_leakage_settings(config: Mapping[str, Any] | None) -> dict[str, Any]:
    base_cfg = load_config()
    leakage_cfg = dict(base_cfg["leakage"])
    windowing_cfg = dict(base_cfg["windowing"])

    if config is not None:
        if "leakage" in config and isinstance(config["leakage"], Mapping):
            leakage_cfg.update(config["leakage"])
        if "windowing" in config and isinstance(config["windowing"], Mapping):
            windowing_cfg.update(config["windowing"])

    strict_ev = bool(leakage_cfg.get("strict_original_evidence_isolation", False))
    shared_ev_sev = (
        LeakageSeverity.ERROR
        if strict_ev
        else LeakageSeverity(leakage_cfg.get("shared_original_evidence_severity", "warning"))
    )

    return {
        "exact_message_error_min_chars": int(
            leakage_cfg.get("exact_message_error_min_chars", 20)
        ),
        "short_exact_message_severity": LeakageSeverity(
            leakage_cfg.get("short_exact_message_severity", "warning")
        ),
        "shared_original_evidence_severity": shared_ev_sev,
        "near_duplicate_min_tokens": int(
            leakage_cfg.get("near_duplicate_min_tokens", 5)
        ),
        "near_duplicate_ngram_size": int(
            leakage_cfg.get("near_duplicate_ngram_size", 3)
        ),
        "near_duplicate_jaccard_threshold": float(
            leakage_cfg.get("near_duplicate_jaccard_threshold", 0.85)
        ),
        "near_duplicate_sequence_threshold": float(
            leakage_cfg.get("near_duplicate_sequence_threshold", 0.85)
        ),
        "near_duplicate_severity": LeakageSeverity(
            leakage_cfg.get("near_duplicate_severity", "warning")
        ),
        "exclude_system_messages": bool(
            leakage_cfg.get("exclude_system_messages", True)
        ),
        "window_size": int(windowing_cfg.get("window_size", 10)),
        "stride": int(windowing_cfg.get("stride", 5)),
    }


def _canonical_sequence_hash(hashes: Sequence[str]) -> str:
    payload = json.dumps(list(hashes), separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalize_for_lexical_similarity(text: str) -> str:
    """Return transient normalized text for lexical comparison without mutating records."""
    normalized = unicodedata.normalize("NFKC", text).lower()
    tokens = _TOKEN_RE.findall(normalized)
    return " ".join(tokens)


def _tokenize_normalized(text: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", text).lower()
    return _TOKEN_RE.findall(normalized)


def _word_ngrams(tokens: Sequence[str], ngram_size: int) -> set[tuple[str, ...]]:
    if len(tokens) < ngram_size or ngram_size < 1:
        return set()
    return {
        tuple(tokens[idx : idx + ngram_size])
        for idx in range(len(tokens) - ngram_size + 1)
    }


def _lexical_similarity(
    tokens_a: Sequence[str],
    norm_a: str,
    tokens_b: Sequence[str],
    norm_b: str,
    *,
    ngram_size: int,
) -> tuple[float, float]:
    ngrams_a = _word_ngrams(tokens_a, ngram_size)
    ngrams_b = _word_ngrams(tokens_b, ngram_size)
    if ngrams_a and ngrams_b:
        union_size = len(ngrams_a | ngrams_b)
        jaccard = len(ngrams_a & ngrams_b) / union_size if union_size else 0.0
    else:
        jaccard = 0.0

    seq_ratio = SequenceMatcher(None, norm_a, norm_b).ratio()
    return jaccard, seq_ratio


def _scoped_msg_id(conversation_id: str, message_id: str) -> str:
    return f"{conversation_id}:{message_id}"


def _validate_inputs_for_leakage(
    conversations: Sequence[ConversationRecord],
    split_assignments: Mapping[str, str],
) -> list[LeakageFinding]:
    findings: list[LeakageFinding] = []
    conversation_ids = [conv.conversation_id for conv in conversations]

    if len(conversation_ids) != len(set(conversation_ids)):
        findings.append(
            LeakageFinding(
                rule_id="duplicate_conversation_id",
                severity=LeakageSeverity.ERROR,
                partitions=[],
                conversation_ids=sorted(conversation_ids),
                message_ids=[],
                detail="Duplicate conversation_id detected during leakage check.",
            )
        )

    missing_splits = sorted(set(conversation_ids) - set(split_assignments))
    extra_splits = sorted(set(split_assignments) - set(conversation_ids))
    invalid_partitions = sorted(
        {
            part
            for part in split_assignments.values()
            if part not in PARTITIONS
        }
    )
    if missing_splits or extra_splits or invalid_partitions:
        findings.append(
            LeakageFinding(
                rule_id="invalid_split_assignments",
                severity=LeakageSeverity.ERROR,
                partitions=invalid_partitions,
                conversation_ids=sorted(set(missing_splits) | set(extra_splits)),
                message_ids=[],
                detail=(
                    "Split assignments must map every conversation cleanly "
                    "to train, dev, or test."
                ),
            )
        )

    return findings


def check_exact_leakage(
    conversations: Sequence[ConversationRecord],
    split_assignments: Mapping[str, str],
    *,
    config: Mapping[str, Any] | None = None,
) -> tuple[list[LeakageFinding], int]:
    """Run exact duplicate, grouping/root, raw message_id corroboration, and evidence-hash checks."""
    settings = _resolve_leakage_settings(config)
    findings: list[LeakageFinding] = []
    checked_windows = 0

    input_errors = _validate_inputs_for_leakage(conversations, split_assignments)
    if input_errors:
        return input_errors, 0

    if not conversations:
        return [], 0

    # 1. Root integrity and family/root grouping separation.
    root_errors = validate_root_integrity(list(conversations))
    for error_text in root_errors:
        findings.append(
            LeakageFinding(
                rule_id="group_root_separation_violation",
                severity=LeakageSeverity.ERROR,
                partitions=[],
                conversation_ids=[],
                message_ids=[],
                detail=f"Root integrity violation: {error_text}",
            )
        )

    if not root_errors:
        for group in build_conversation_groups(conversations):
            group_partitions = sorted(
                {split_assignments[cid] for cid in group}
            )
            if len(group_partitions) > 1:
                findings.append(
                    LeakageFinding(
                        rule_id="group_root_separation_violation",
                        severity=LeakageSeverity.ERROR,
                        partitions=group_partitions,
                        conversation_ids=sorted(group),
                        message_ids=[],
                        detail=(
                            "Related conversations sharing template_family or "
                            f"effective_root_id span partitions {group_partitions}."
                        ),
                    )
                )

    # Index non-system messages (and raw message_ids across partitions).
    by_msg_hash: dict[str, list[tuple[str, str, MessageRecord]]] = defaultdict(list)
    by_raw_msg_id: dict[str, list[tuple[str, str, MessageRecord]]] = defaultdict(list)
    by_orig_evidence: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    by_conv_hash: dict[str, list[tuple[str, str]]] = defaultdict(list)
    by_window_hash: dict[str, list[tuple[str, str, list[str]]]] = defaultdict(list)

    for conv in conversations:
        cid = conv.conversation_id
        partition = split_assignments[cid]
        non_sys_hashes: list[str] = []

        for msg in conv.messages:
            if msg.original_evidence_sha256 is not None:
                by_orig_evidence[msg.original_evidence_sha256].append(
                    (partition, cid, _scoped_msg_id(cid, msg.message_id))
                )

            if settings["exclude_system_messages"] and msg.is_system:
                continue

            by_raw_msg_id[msg.message_id].append((partition, cid, msg))
            content_hash = compute_text_sha256(msg.content)
            non_sys_hashes.append(content_hash)
            by_msg_hash[content_hash].append((partition, cid, msg))

        if non_sys_hashes:
            conv_hash = _canonical_sequence_hash(non_sys_hashes)
            by_conv_hash[conv_hash].append((partition, cid))

        windows = build_message_windows(
            conv.messages,
            window_size=settings["window_size"],
            stride=settings["stride"],
            exclude_system_messages=settings["exclude_system_messages"],
        )
        checked_windows += len(windows)
        for window in windows:
            win_hashes = [compute_text_sha256(m.content) for m in window]
            win_hash = _canonical_sequence_hash(win_hashes)
            scoped_ids = [_scoped_msg_id(cid, m.message_id) for m in window]
            by_window_hash[win_hash].append((partition, cid, scoped_ids))

    # 2. Exact cross-partition message hash overlaps.
    min_chars = settings["exact_message_error_min_chars"]
    short_severity = settings["short_exact_message_severity"]
    for content_hash, occurrences in sorted(by_msg_hash.items()):
        parts = sorted({occ[0] for occ in occurrences})
        if len(parts) <= 1:
            continue
        cids = sorted({occ[1] for occ in occurrences})
        scoped_ids = sorted({_scoped_msg_id(occ[1], occ[2].message_id) for occ in occurrences})
        stripped_len = len(occurrences[0][2].content.strip())
        if stripped_len < min_chars:
            findings.append(
                LeakageFinding(
                    rule_id="exact_shared_short_message_hash",
                    severity=short_severity,
                    partitions=parts,
                    conversation_ids=cids,
                    message_ids=scoped_ids,
                    detail=(
                        f"Short exact message (<{min_chars} chars, len={stripped_len}) "
                        f"with hash {content_hash[:12]} appears across partitions {parts}."
                    ),
                )
            )
        else:
            findings.append(
                LeakageFinding(
                    rule_id="exact_shared_message_hash",
                    severity=LeakageSeverity.ERROR,
                    partitions=parts,
                    conversation_ids=cids,
                    message_ids=scoped_ids,
                    detail=(
                        f"Exact message hash {content_hash[:12]} (>={min_chars} chars) "
                        f"appears across partitions {parts}."
                    ),
                )
            )

    # 3. Exact cross-partition conversation hash overlaps.
    for conv_hash, occurrences in sorted(by_conv_hash.items()):
        parts = sorted({occ[0] for occ in occurrences})
        if len(parts) <= 1:
            continue
        cids = sorted({occ[1] for occ in occurrences})
        findings.append(
            LeakageFinding(
                rule_id="exact_shared_conversation_hash",
                severity=LeakageSeverity.ERROR,
                partitions=parts,
                conversation_ids=cids,
                message_ids=[],
                detail=(
                    f"Exact non-system conversation sequence hash {conv_hash[:12]} "
                    f"appears across partitions {parts}."
                ),
            )
        )

    # 4. Exact cross-partition window hash overlaps.
    for win_hash, occurrences in sorted(by_window_hash.items()):
        parts = sorted({occ[0] for occ in occurrences})
        if len(parts) <= 1:
            continue
        cids = sorted({occ[1] for occ in occurrences})
        scoped_ids = sorted({mid for occ in occurrences for mid in occ[2]})
        findings.append(
            LeakageFinding(
                rule_id="exact_shared_window_hash",
                severity=LeakageSeverity.ERROR,
                partitions=parts,
                conversation_ids=cids,
                message_ids=scoped_ids,
                detail=(
                    f"Exact message window hash {win_hash[:12]} appears across "
                    f"partitions {parts}."
                ),
            )
        )

    # 5. Raw message_id overlap across partitions (requires corroboration; otherwise NOT leakage).
    for raw_id, occurrences in sorted(by_raw_msg_id.items()):
        parts = sorted({occ[0] for occ in occurrences})
        if len(parts) <= 1:
            continue

        # Pairwise cross-partition inspection.
        strong_corroborations: list[tuple[str, str, str, str]] = []
        partial_corroborations: list[tuple[str, str, str, str]] = []

        for idx in range(len(occurrences)):
            part_a, cid_a, msg_a = occurrences[idx]
            hash_a = compute_text_sha256(msg_a.content)
            norm_a = normalize_for_lexical_similarity(msg_a.content)
            toks_a = _tokenize_normalized(msg_a.content)
            for jdx in range(idx + 1, len(occurrences)):
                part_b, cid_b, msg_b = occurrences[jdx]
                if part_a == part_b:
                    continue
                hash_b = compute_text_sha256(msg_b.content)
                same_hash = hash_a == hash_b
                same_orig = (
                    msg_a.original_evidence_sha256 is not None
                    and msg_a.original_evidence_sha256 == msg_b.original_evidence_sha256
                )
                stripped_len = len(msg_a.content.strip())

                if same_hash and (stripped_len >= min_chars or same_orig):
                    strong_corroborations.append((part_a, cid_a, part_b, cid_b))
                    continue

                if same_orig or same_hash:
                    partial_corroborations.append((part_a, cid_a, part_b, cid_b))
                    continue

                norm_b = normalize_for_lexical_similarity(msg_b.content)
                toks_b = _tokenize_normalized(msg_b.content)
                if (
                    len(toks_a) >= settings["near_duplicate_min_tokens"]
                    and len(toks_b) >= settings["near_duplicate_min_tokens"]
                ):
                    jaccard, seq_ratio = _lexical_similarity(
                        toks_a,
                        norm_a,
                        toks_b,
                        norm_b,
                        ngram_size=settings["near_duplicate_ngram_size"],
                    )
                    if (
                        jaccard >= settings["near_duplicate_jaccard_threshold"]
                        or seq_ratio >= settings["near_duplicate_sequence_threshold"]
                    ):
                        partial_corroborations.append((part_a, cid_a, part_b, cid_b))

        if strong_corroborations:
            pair_parts = sorted({p for item in strong_corroborations for p in (item[0], item[2])})
            pair_cids = sorted({c for item in strong_corroborations for c in (item[1], item[3])})
            findings.append(
                LeakageFinding(
                    rule_id="shared_raw_message_id_corroborated",
                    severity=LeakageSeverity.ERROR,
                    partitions=pair_parts,
                    conversation_ids=pair_cids,
                    message_ids=[_scoped_msg_id(cid, raw_id) for cid in pair_cids],
                    detail=(
                        f"Shared raw message_id {raw_id!r} across partitions {pair_parts} "
                        "is corroborated by matching content/provenance."
                    ),
                )
            )
        elif partial_corroborations:
            pair_parts = sorted({p for item in partial_corroborations for p in (item[0], item[2])})
            pair_cids = sorted({c for item in partial_corroborations for c in (item[1], item[3])})
            findings.append(
                LeakageFinding(
                    rule_id="shared_raw_message_id_partial_corroboration",
                    severity=LeakageSeverity.WARNING,
                    partitions=pair_parts,
                    conversation_ids=pair_cids,
                    message_ids=[_scoped_msg_id(cid, raw_id) for cid in pair_cids],
                    detail=(
                        f"Shared raw message_id {raw_id!r} across partitions {pair_parts} "
                        "has partial provenance/short-text overlap (reported as warning)."
                    ),
                )
            )

    # 6. Shared original_evidence_sha256 across partitions (warning by default).
    orig_severity = settings["shared_original_evidence_severity"]
    for evidence_hash, occurrences in sorted(by_orig_evidence.items()):
        parts = sorted({occ[0] for occ in occurrences})
        if len(parts) <= 1:
            continue
        cids = sorted({occ[1] for occ in occurrences})
        scoped_ids = sorted({occ[2] for occ in occurrences})
        findings.append(
            LeakageFinding(
                rule_id="shared_original_evidence_sha256",
                severity=orig_severity,
                partitions=parts,
                conversation_ids=cids,
                message_ids=scoped_ids,
                detail=(
                    f"original_evidence_sha256 {evidence_hash[:12]} appears across "
                    f"partitions {parts}."
                ),
            )
        )

    return findings, checked_windows


def check_near_duplicate_leakage(
    conversations: Sequence[ConversationRecord],
    split_assignments: Mapping[str, str],
    *,
    config: Mapping[str, Any] | None = None,
) -> list[LeakageFinding]:
    """Detect cross-partition near-duplicate messages and windows using lexical similarity."""
    settings = _resolve_leakage_settings(config)
    findings: list[LeakageFinding] = []

    input_errors = _validate_inputs_for_leakage(conversations, split_assignments)
    if input_errors or not conversations:
        return []

    min_tokens = settings["near_duplicate_min_tokens"]
    ngram_size = settings["near_duplicate_ngram_size"]
    jaccard_thresh = settings["near_duplicate_jaccard_threshold"]
    seq_thresh = settings["near_duplicate_sequence_threshold"]
    severity = settings["near_duplicate_severity"]

    # Deduplicate identical normalized strings within each partition to stay bounded.
    # Key: (partition, norm_text) -> (tokens, exact_hashes, conversation_ids, scoped_msg_ids)
    msg_buckets: dict[
        tuple[str, str],
        tuple[list[str], set[str], set[str], set[str]],
    ] = {}
    win_buckets: dict[
        tuple[str, str],
        tuple[list[str], set[str], set[str], set[str]],
    ] = {}

    for conv in conversations:
        cid = conv.conversation_id
        partition = split_assignments[cid]

        for msg in conv.messages:
            if settings["exclude_system_messages"] and msg.is_system:
                continue
            tokens = _tokenize_normalized(msg.content)
            if len(tokens) < min_tokens:
                continue
            norm_text = " ".join(tokens)
            content_hash = compute_text_sha256(msg.content)
            scoped_id = _scoped_msg_id(cid, msg.message_id)
            key = (partition, norm_text)
            if key not in msg_buckets:
                msg_buckets[key] = (tokens, {content_hash}, {cid}, {scoped_id})
            else:
                _, hashes, cids, mids = msg_buckets[key]
                hashes.add(content_hash)
                cids.add(cid)
                mids.add(scoped_id)

        windows = build_message_windows(
            conv.messages,
            window_size=settings["window_size"],
            stride=settings["stride"],
            exclude_system_messages=settings["exclude_system_messages"],
        )
        for window in windows:
            win_text = " ".join(m.content for m in window)
            tokens = _tokenize_normalized(win_text)
            if len(tokens) < min_tokens:
                continue
            norm_text = " ".join(tokens)
            win_hash = _canonical_sequence_hash(
                [compute_text_sha256(m.content) for m in window]
            )
            scoped_ids = {_scoped_msg_id(cid, m.message_id) for m in window}
            key = (partition, norm_text)
            if key not in win_buckets:
                win_buckets[key] = (tokens, {win_hash}, {cid}, scoped_ids)
            else:
                _, hashes, cids, mids = win_buckets[key]
                hashes.add(win_hash)
                cids.add(cid)
                mids.update(scoped_ids)

    def _compare_buckets(
        buckets: dict[tuple[str, str], tuple[list[str], set[str], set[str], set[str]]],
        rule_id: str,
        unit_label: str,
    ) -> None:
        # Order by normalized string length so SequenceMatcher length bounds prune via bisect.
        items = sorted(buckets.items(), key=lambda kv: (len(kv[0][1]), kv[0][0], kv[0][1]))
        total = len(items)
        if total < 2:
            return

        precomputed: list[
            tuple[str, str, set[str], set[str], set[str], set[tuple[str, ...]], int]
        ] = []
        lengths: list[int] = []
        ngram_index: dict[tuple[str, ...], list[int]] = defaultdict(list)

        for idx, ((part, norm), (toks, hashes, cids, mids)) in enumerate(items):
            ngrams = _word_ngrams(toks, ngram_size)
            for ng in ngrams:
                ngram_index[ng].append(idx)
            norm_len = len(norm)
            lengths.append(norm_len)
            precomputed.append((part, norm, hashes, cids, mids, ngrams, norm_len))

        local_findings: list[LeakageFinding] = []

        for idx in range(total):
            part_a, norm_a, hashes_a, cids_a, mids_a, ngrams_a, len_a = precomputed[idx]

            # Candidate set 1: n-gram inverted index (lossless for jaccard > 0).
            if jaccard_thresh <= 0.0:
                jaccard_candidates: set[int] = set(range(idx + 1, total))
            else:
                jaccard_candidates = set()
                if ngrams_a:
                    for ng in ngrams_a:
                        for cand_idx in ngram_index[ng]:
                            if cand_idx > idx:
                                jaccard_candidates.add(cand_idx)

            # Candidate set 2: exact SequenceMatcher length window (lossless upper bound).
            if seq_thresh <= 0.0:
                seq_end = total
            else:
                max_len_b = math.floor(len_a * (2.0 - seq_thresh) / seq_thresh) + 1
                seq_end = bisect_right(lengths, max_len_b, lo=idx + 1)

            candidate_indices = sorted(jaccard_candidates | set(range(idx + 1, seq_end)))

            for jdx in candidate_indices:
                part_b, norm_b, hashes_b, cids_b, mids_b, ngrams_b, len_b = precomputed[jdx]
                if part_a == part_b:
                    continue
                # Keep exact duplicates strictly separate from near-duplicates.
                if hashes_a & hashes_b:
                    continue

                # Exact upper-bound checks before computing full SequenceMatcher.ratio().
                jaccard = 0.0
                passes_jaccard = False
                if jdx in jaccard_candidates or jaccard_thresh <= 0.0:
                    if ngrams_a and ngrams_b:
                        min_g = min(len(ngrams_a), len(ngrams_b))
                        max_g = max(len(ngrams_a), len(ngrams_b))
                        if max_g and (min_g / max_g) >= jaccard_thresh:
                            union_size = len(ngrams_a | ngrams_b)
                            jaccard = len(ngrams_a & ngrams_b) / union_size if union_size else 0.0
                            passes_jaccard = jaccard >= jaccard_thresh
                    elif jaccard_thresh <= 0.0:
                        passes_jaccard = True

                sm = SequenceMatcher(None, norm_a, norm_b)
                passes_seq = False
                seq_ratio = 0.0
                if seq_thresh <= 0.0:
                    seq_ratio = sm.ratio()
                    passes_seq = seq_ratio >= seq_thresh
                elif jdx < seq_end and sm.real_quick_ratio() >= seq_thresh and sm.quick_ratio() >= seq_thresh:
                    seq_ratio = sm.ratio()
                    passes_seq = seq_ratio >= seq_thresh

                if not passes_jaccard and not passes_seq:
                    continue

                # Compute the companion metric accurately once threshold is confirmed.
                if not passes_seq and jdx not in range(idx + 1, seq_end):
                    seq_ratio = sm.ratio()
                elif not passes_seq and seq_ratio == 0.0:
                    seq_ratio = sm.ratio()
                if not passes_jaccard and jaccard == 0.0 and ngrams_a and ngrams_b:
                    union_size = len(ngrams_a | ngrams_b)
                    jaccard = len(ngrams_a & ngrams_b) / union_size if union_size else 0.0

                local_findings.append(
                    LeakageFinding(
                        rule_id=rule_id,
                        severity=severity,
                        partitions=sorted({part_a, part_b}),
                        conversation_ids=sorted(cids_a | cids_b),
                        message_ids=sorted(mids_a | mids_b),
                        similarity_score=round(max(jaccard, seq_ratio), 6),
                        detail=(
                            f"Near-duplicate {unit_label} lexical similarity across "
                            f"partitions {sorted({part_a, part_b})}: "
                            f"ngram_jaccard={jaccard:.3f}, sequence_ratio={seq_ratio:.3f}."
                        ),
                    )
                )

        local_findings.sort(
            key=lambda f: (f.partitions, f.conversation_ids, f.message_ids)
        )
        findings.extend(local_findings)

    _compare_buckets(msg_buckets, "near_duplicate_message_lexical", "message")
    _compare_buckets(win_buckets, "near_duplicate_window_lexical", "window")

    return findings


def detect_leakage(
    conversations: Sequence[ConversationRecord],
    split_assignments: Mapping[str, str],
    *,
    config: Mapping[str, Any] | None = None,
) -> LeakageReport:
    """Run separate exact and near-duplicate cross-partition leakage passes."""
    exact_findings, checked_windows = check_exact_leakage(
        conversations,
        split_assignments,
        config=config,
    )
    near_findings = check_near_duplicate_leakage(
        conversations,
        split_assignments,
        config=config,
    )

    all_findings = exact_findings + near_findings
    error_count = sum(
        1 for item in all_findings if item.severity == LeakageSeverity.ERROR
    )
    warning_count = sum(
        1 for item in all_findings if item.severity == LeakageSeverity.WARNING
    )

    return LeakageReport(
        passed=error_count == 0,
        error_count=error_count,
        warning_count=warning_count,
        findings=all_findings,
        checked_conversations=len(conversations),
        checked_windows=checked_windows,
        limitations=list(DEFAULT_LIMITATIONS),
    )
