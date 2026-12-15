"""Dataset policy and integrity validation for KAAVAL-AI D2."""

from __future__ import annotations

import json
from pathlib import Path
from collections import defaultdict
from typing import Any, Optional

from .schemas import (
    AnnotationLabel,
    AnnotationSource,
    AdjudicationRecord,
    ConversationRecord,
    GroomingStage,
    AnnotatorSubmission,
    MessageRecord,
    UnknownReason,
    build_message_windows,
    compute_text_sha256,
)
from .split import build_conversation_groups


CONFIG_PATH = Path(__file__).with_name("config.json")

EXPECTED_STAGES = [
    "trust",
    "isolation",
    "secrecy",
    "sexualization",
    "coercion",
]

EXPECTED_LABELS = [
    "present",
    "absent",
    "unknown",
    "not_applicable",
]

EXPECTED_UNKNOWN_REASONS = [
    "ambiguous_context",
    "insufficient_history",
    "incomplete_export",
    "non_target_speaker_ambiguity",
    "language_translation_uncertain",
    "other",
]

EXPECTED_ANNOTATION_SOURCES = [
    "human_annotator",
    "independent_human_annotator",
    "qualified_human_expert",
]

EXPECTED_REJECTED_SOURCES = [
    "llm",
    "model_generated",
    "pseudo_label",
    "weak_supervision",
    "rule_engine",
    "heuristic",
]


EXPECTED_TOP_LEVEL_KEYS = {
    "schema_version",
    "random_seed",
    "approved_stages",
    "approved_labels",
    "unknown_reasons",
    "annotation_policy",
    "annotation_provenance",
    "split",
    "windowing",
    "provenance",
    "leakage",
    "kappa",
    "export",
}


def _is_exact_int(value: Any, expected: int) -> bool:
    return type(value) is int and value == expected


def _is_exact_bool(value: Any, expected: bool) -> bool:
    return type(value) is bool and value is expected


def _is_exact_float(value: Any, expected: float) -> bool:
    return (
        isinstance(value, (int, float))
        and type(value) is not bool
        and float(value) == float(expected)
    )


def _check_dict_keys(
    section: Any,
    expected_keys: set[str],
    section_name: str,
    errors: list[str],
) -> bool:
    if not isinstance(section, dict):
        errors.append(f"{section_name} must be a JSON object")
        return False
    missing = sorted(expected_keys - set(section.keys()))
    unexpected = sorted(set(section.keys()) - expected_keys)
    if missing:
        errors.append(f"{section_name} missing required key(s): {missing}")
    if unexpected:
        errors.append(f"{section_name} has unexpected key(s): {unexpected}")
    return True


def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Load the JSON dataset configuration."""
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def validate_config(config: dict[str, Any]) -> list[str]:
    """Reject deviations from the approved D2 policy, unknown keys, and invalid types."""

    errors: list[str] = []

    if not _check_dict_keys(config, EXPECTED_TOP_LEVEL_KEYS, "config", errors):
        return errors

    if config.get("schema_version") != "1.0":
        errors.append("schema_version must be 1.0")

    if not _is_exact_int(config.get("random_seed"), 42):
        errors.append("random_seed must be integer 42")

    if config.get("approved_stages") != EXPECTED_STAGES:
        errors.append("approved_stages must contain exactly the five ML stages")

    if config.get("approved_labels") != EXPECTED_LABELS:
        errors.append("approved_labels do not match the approved label set")

    if config.get("unknown_reasons") != EXPECTED_UNKNOWN_REASONS:
        errors.append("unknown_reasons do not match the approved allowlist")

    policy = config.get("annotation_policy")
    required_policy_bools = {
        "one_target_actor_per_conversation": True,
        "require_full_stage_coverage": True,
        "system_messages_excluded": True,
        "require_third_party_adjudication": True,
        "expert_verified_substitutes_double_annotation": False,
    }
    policy_keys = {
        "one_target_actor_per_conversation",
        "require_full_stage_coverage",
        "target_actor_labels",
        "non_target_actor_labels",
        "system_messages_excluded",
        "minimum_annotators",
        "double_annotated_splits",
        "require_third_party_adjudication",
        "expert_verified_substitutes_double_annotation",
    }
    if _check_dict_keys(policy, policy_keys, "annotation_policy", errors):
        for key, expected in required_policy_bools.items():
            if not _is_exact_bool(policy.get(key), expected):
                errors.append(f"annotation_policy.{key} must equal {expected!r}")
        if policy.get("target_actor_labels") != ["present", "absent", "unknown"]:
            errors.append(
                "annotation_policy.target_actor_labels must equal ['present', 'absent', 'unknown']"
            )
        if policy.get("non_target_actor_labels") != ["not_applicable"]:
            errors.append(
                "annotation_policy.non_target_actor_labels must equal ['not_applicable']"
            )
        if policy.get("double_annotated_splits") != ["dev", "test"]:
            errors.append(
                "annotation_policy.double_annotated_splits must equal ['dev', 'test']"
            )
        min_ann = policy.get("minimum_annotators")
        if _check_dict_keys(
            min_ann,
            {"train", "dev", "test"},
            "annotation_policy.minimum_annotators",
            errors,
        ):
            for part, exp_min in (("train", 1), ("dev", 2), ("test", 2)):
                if not _is_exact_int(min_ann.get(part), exp_min):
                    errors.append(
                        f"annotation_policy.minimum_annotators.{part} must equal integer {exp_min}"
                    )

    provenance = config.get("annotation_provenance")
    prov_ann_keys = {"human_only", "allowed_sources", "rejected_sources"}
    if _check_dict_keys(provenance, prov_ann_keys, "annotation_provenance", errors):
        if not _is_exact_bool(provenance.get("human_only"), True):
            errors.append("annotation_provenance.human_only must be true")
        if provenance.get("allowed_sources") != EXPECTED_ANNOTATION_SOURCES:
            errors.append("annotation_provenance.allowed_sources is invalid")
        if provenance.get("rejected_sources") != EXPECTED_REJECTED_SOURCES:
            errors.append("annotation_provenance.rejected_sources is invalid")

    split = config.get("split")
    split_keys = {"ratios", "group_by", "keep_groups_intact", "all_partitions_non_empty"}
    if _check_dict_keys(split, split_keys, "split", errors):
        ratios = split.get("ratios")
        if _check_dict_keys(ratios, {"train", "dev", "test"}, "split.ratios", errors):
            for part, exp_ratio in (("train", 0.70), ("dev", 0.15), ("test", 0.15)):
                if not _is_exact_float(ratios.get(part), exp_ratio):
                    errors.append(f"split.ratios.{part} must be {exp_ratio}")
        if split.get("group_by") != ["template_family", "effective_root_id"]:
            errors.append("split.group_by must preserve family and root grouping")
        if not _is_exact_bool(split.get("keep_groups_intact"), True):
            errors.append("split.keep_groups_intact must be true")
        if not _is_exact_bool(split.get("all_partitions_non_empty"), True):
            errors.append("split.all_partitions_non_empty must be true")

    windowing = config.get("windowing")
    windowing_keys = {"window_size", "stride", "exclude_system_messages"}
    if _check_dict_keys(windowing, windowing_keys, "windowing", errors):
        if not _is_exact_int(windowing.get("window_size"), 10):
            errors.append("window_size must be integer 10")
        if not _is_exact_int(windowing.get("stride"), 5):
            errors.append("window stride must be integer 5")
        if not _is_exact_bool(windowing.get("exclude_system_messages"), True):
            errors.append("System messages must be excluded from windows")

    provenance_config = config.get("provenance")
    expected_provenance = {
        "hash_algorithm": "sha256",
        "text_encoding": "utf-8",
        "hash_convention": "sha256(content.encode('utf-8')).hexdigest()",
        "original_evidence_hash_field": "original_evidence_sha256",
        "tool_computed_hash_field": "dataset_text_sha256",
        "character_offsets_optional": True,
        "fabricate_offsets": False,
    }
    if _check_dict_keys(
        provenance_config, set(expected_provenance.keys()), "provenance", errors
    ):
        for key, expected in expected_provenance.items():
            val = provenance_config.get(key)
            ok = (
                _is_exact_bool(val, expected)
                if type(expected) is bool
                else val == expected
            )
            if not ok:
                errors.append(f"provenance.{key} must equal {expected!r}")

    leakage_config = config.get("leakage")
    leakage_keys = {
        "exact_message_error_min_chars",
        "short_exact_message_severity",
        "shared_original_evidence_severity",
        "strict_original_evidence_isolation",
        "near_duplicate_min_tokens",
        "near_duplicate_ngram_size",
        "near_duplicate_jaccard_threshold",
        "near_duplicate_sequence_threshold",
        "near_duplicate_severity",
        "exclude_system_messages",
    }
    if _check_dict_keys(leakage_config, leakage_keys, "leakage", errors):
        if not _is_exact_int(leakage_config.get("exact_message_error_min_chars"), 20):
            errors.append("leakage.exact_message_error_min_chars must equal integer 20")
        if leakage_config.get("short_exact_message_severity") != "warning":
            errors.append("leakage.short_exact_message_severity must equal 'warning'")
        if leakage_config.get("shared_original_evidence_severity") != "warning":
            errors.append("leakage.shared_original_evidence_severity must equal 'warning'")
        if type(leakage_config.get("strict_original_evidence_isolation")) is not bool:
            errors.append("leakage.strict_original_evidence_isolation must be a boolean")
        if not _is_exact_int(leakage_config.get("near_duplicate_min_tokens"), 5):
            errors.append("leakage.near_duplicate_min_tokens must equal integer 5")
        if not _is_exact_int(leakage_config.get("near_duplicate_ngram_size"), 3):
            errors.append("leakage.near_duplicate_ngram_size must equal integer 3")
        if not _is_exact_float(leakage_config.get("near_duplicate_jaccard_threshold"), 0.85):
            errors.append("leakage.near_duplicate_jaccard_threshold must equal 0.85")
        if not _is_exact_float(leakage_config.get("near_duplicate_sequence_threshold"), 0.85):
            errors.append("leakage.near_duplicate_sequence_threshold must equal 0.85")
        if leakage_config.get("near_duplicate_severity") != "warning":
            errors.append("leakage.near_duplicate_severity must equal 'warning'")
        if not _is_exact_bool(leakage_config.get("exclude_system_messages"), True):
            errors.append("leakage.exclude_system_messages must equal True")

    kappa_config = config.get("kappa")
    kappa_keys = {
        "min_samples",
        "advisory_only",
        "views",
        "exclude_non_target_not_applicable",
        "exclude_system_messages",
        "exclude_adjudications_and_expert_reviews",
    }
    if _check_dict_keys(kappa_config, kappa_keys, "kappa", errors):
        if not _is_exact_int(kappa_config.get("min_samples"), 10):
            errors.append("kappa.min_samples must equal integer 10")
        if not _is_exact_bool(kappa_config.get("advisory_only"), True):
            errors.append("kappa.advisory_only must equal True")
        if kappa_config.get("views") != ["three_class", "resolved_binary"]:
            errors.append("kappa.views must equal ['three_class', 'resolved_binary']")
        for bkey in (
            "exclude_non_target_not_applicable",
            "exclude_system_messages",
            "exclude_adjudications_and_expert_reviews",
        ):
            if not _is_exact_bool(kappa_config.get(bkey), True):
                errors.append(f"kappa.{bkey} must equal True")

    export_config = config.get("export")
    export_keys = {
        "allow_real_evidence_export",
        "require_explicit_authorization",
        "default_overwrite_policy",
        "allowed_overwrite_policies",
        "canonical_encoding",
        "manifest_filename",
    }
    if _check_dict_keys(export_config, export_keys, "export", errors):
        if not _is_exact_bool(export_config.get("allow_real_evidence_export"), False):
            errors.append("export.allow_real_evidence_export must equal False")
        if not _is_exact_bool(export_config.get("require_explicit_authorization"), True):
            errors.append("export.require_explicit_authorization must equal True")
        if export_config.get("default_overwrite_policy") != "fail":
            errors.append("export.default_overwrite_policy must equal 'fail'")
        if export_config.get("allowed_overwrite_policies") != ["fail"]:
            errors.append("export.allowed_overwrite_policies must equal ['fail']")
        if export_config.get("canonical_encoding") != "utf-8":
            errors.append("export.canonical_encoding must equal 'utf-8'")
        if export_config.get("manifest_filename") != "manifest.json":
            errors.append("export.manifest_filename must equal 'manifest.json'")

    return errors


def _expected_pairs(
    conversation: ConversationRecord,
) -> set[tuple[str, GroomingStage]]:
    """All non-system message/stage combinations."""

    return {
        (message.message_id, stage)
        for message in conversation.messages
        if not message.is_system
        for stage in GroomingStage
    }


def _validate_label_for_message(
    message_id: str,
    label: AnnotationLabel,
    reason: Optional[UnknownReason],
    message_lookup: dict,
    target_actor_id: str,
    errors: list[str],
    context: str,
) -> None:
    """Check target/non-target label rules and message eligibility."""

    message = message_lookup.get(message_id)

    if message is None:
        errors.append(f"{context}: unknown message_id {message_id!r}")
        return

    if message.is_system:
        errors.append(f"{context}: system message {message_id!r} cannot be labelled")
        return

    if message.speaker_id == target_actor_id:
        if label == AnnotationLabel.NOT_APPLICABLE:
            errors.append(
                f"{context}: target actor message {message_id!r} "
                "cannot use not_applicable"
            )
    else:
        if label != AnnotationLabel.NOT_APPLICABLE:
            errors.append(
                f"{context}: non-target message {message_id!r} "
                "must use not_applicable"
            )

    if label == AnnotationLabel.UNKNOWN and reason is None:
        errors.append(
            f"{context}: unknown label for {message_id!r} requires a reason"
        )

    if label != AnnotationLabel.UNKNOWN and reason is not None:
        errors.append(
            f"{context}: non-unknown label for {message_id!r} "
            "cannot have an unknown reason"
        )


def find_disagreed_message_stages(
    submissions: list[AnnotatorSubmission],
) -> set[tuple[str, GroomingStage]]:
    """Return message/stage pairs with differing (label, unknown_reason) decisions."""

    decisions: dict[
        tuple[str, GroomingStage],
        set[tuple[AnnotationLabel, Optional[UnknownReason]]],
    ] = defaultdict(set)

    for submission in submissions:
        for annotation in submission.annotations:
            decisions[(annotation.message_id, annotation.stage)].add(
                (annotation.label, annotation.unknown_reason)
            )

    return {
        pair for pair, values in decisions.items()
        if len(values) > 1
    }



def _annotation_is_valid_for_message(
    annotation,
    message_lookup: dict,
    target_actor_id: str,
) -> bool:
    """Return whether an annotation satisfies message and label rules."""

    message = message_lookup.get(annotation.message_id)

    if message is None or message.is_system:
        return False

    if message.speaker_id == target_actor_id:
        if annotation.label == AnnotationLabel.NOT_APPLICABLE:
            return False
    elif annotation.label != AnnotationLabel.NOT_APPLICABLE:
        return False

    if annotation.label == AnnotationLabel.UNKNOWN:
        return annotation.unknown_reason is not None

    return annotation.unknown_reason is None


def validate_conversation(
    conversation: ConversationRecord,
    submissions: list[AnnotatorSubmission],
    adjudications: list[AdjudicationRecord],
    split: str,
) -> list[str]:
    """Validate annotations and adjudication for one conversation."""

    errors: list[str] = []
    cid = conversation.conversation_id

    message_lookup = {
        message.message_id: message
        for message in conversation.messages
    }

    for message in conversation.messages:
        if message.dataset_text_sha256 is not None:
            normalized_hash = message.dataset_text_sha256.strip().lower()
            expected_hash = compute_text_sha256(message.content)
            if normalized_hash != expected_hash:
                errors.append(
                    f"{cid}: message {message.message_id!r} dataset_text_sha256 "
                    "does not match sha256(content.encode('utf-8'))"
                )

    expected = _expected_pairs(conversation)

    # Submissions must belong to this conversation.
    valid_submissions = []
    for submission in submissions:
        if submission.conversation_id != cid:
            errors.append(
                f"{cid}: submission belongs to {submission.conversation_id}"
            )
        else:
            valid_submissions.append(submission)

    # Only submissions belonging to this conversation count.
    # Annotator identities must be distinct.
    annotator_ids = [
        submission.annotator_id for submission in valid_submissions
    ]

    duplicate_annotators = len(annotator_ids) != len(set(annotator_ids))

    if duplicate_annotators:
        errors.append(f"{cid}: duplicate annotator identities")

    minimums = {"train": 1, "dev": 2, "test": 2}

    if split not in minimums:
        errors.append(f"{cid}: invalid split {split!r}")
        return errors

    if len(set(annotator_ids)) < minimums[split]:
        errors.append(
            f"{cid}: {split} requires at least "
            f"{minimums[split]} distinct annotator(s)"
        )

    # Validate every annotator's complete coverage.
    for submission in valid_submissions:
        actual = {
            (annotation.message_id, annotation.stage)
            for annotation in submission.annotations
        }

        missing = expected - actual
        extra = actual - expected

        if missing:
            errors.append(
                f"{cid}: annotator {submission.annotator_id} "
                f"has {len(missing)} missing annotation pair(s)"
            )

        if extra:
            errors.append(
                f"{cid}: annotator {submission.annotator_id} "
                f"has {len(extra)} unsupported annotation pair(s)"
            )

        for annotation in submission.annotations:
            _validate_label_for_message(
                annotation.message_id,
                annotation.label,
                annotation.unknown_reason,
                message_lookup,
                conversation.target_actor_id,
                errors,
                f"annotator {submission.annotator_id}",
            )

    # Determine disagreements only after identity checks.
    # Invalid duplicate identities must not influence disagreement detection.

    # Disagreement detection requires complete submissions from
    # distinct annotators. Incomplete submissions cannot create
    # adjudication requirements.
    submissions_complete = (
        bool(valid_submissions)
        and not duplicate_annotators
        and all(
            submission.conversation_id == cid
            and {
                (annotation.message_id, annotation.stage)
                for annotation in submission.annotations
            } == expected
            and all(
                _annotation_is_valid_for_message(
                    annotation,
                    message_lookup,
                    conversation.target_actor_id,
                )
                for annotation in submission.annotations
            )
            for submission in valid_submissions
        )
    )

    disputed = (
        find_disagreed_message_stages(valid_submissions)
        if submissions_complete
        else set()
    )

    adjudication_pairs: set[tuple[str, GroomingStage]] = set()
    adjudicator_ids: list[str] = []

    for adjudication in adjudications:
        if adjudication.conversation_id != cid:
            errors.append(
                f"{cid}: adjudication belongs to "
                f"{adjudication.conversation_id}"
            )
            # A record for another conversation cannot resolve
            # disputes or establish adjudicator independence here.
            continue

        adjudicator_ids.append(adjudication.adjudicator_id)

        for annotation in adjudication.annotations:
            pair = (annotation.message_id, annotation.stage)

            if pair in adjudication_pairs:
                errors.append(
                    f"{cid}: duplicate adjudication pair {pair}"
                )

            adjudication_pairs.add(pair)

            _validate_label_for_message(
                annotation.message_id,
                annotation.label,
                annotation.unknown_reason,
                message_lookup,
                conversation.target_actor_id,
                errors,
                f"adjudicator {adjudication.adjudicator_id}",
            )

            if pair not in disputed:
                errors.append(
                    f"{cid}: adjudication supplied for non-disputed pair {pair}"
                )

    # Every disputed pair needs exactly one resolution.
    missing_adjudications = disputed - adjudication_pairs

    if missing_adjudications:
        errors.append(
            f"{cid}: {len(missing_adjudications)} disputed pair(s) "
            "lack adjudication"
        )

    # Adjudicator must be independent of all original annotators.
    for adjudicator_id in adjudicator_ids:
        if adjudicator_id in set(annotator_ids):
            errors.append(
                f"{cid}: adjudicator {adjudicator_id!r} "
                "is also an original annotator"
            )

    return errors


def validate_root_integrity(
    conversations: list[ConversationRecord],
) -> list[str]:
    """Check root references, missing roots, and circular chains."""

    errors: list[str] = []

    by_id = {conversation.conversation_id: conversation for conversation in conversations}

    if len(by_id) != len(conversations):
        errors.append("Duplicate conversation IDs after normalization")

    for conversation in conversations:
        root_id = conversation.root_conversation_id

        if root_id is not None and root_id not in by_id:
            errors.append(
                f"{conversation.conversation_id}: missing root conversation {root_id}"
            )

    for conversation in conversations:
        visited: set[str] = set()
        current_id = conversation.conversation_id

        while current_id in by_id:
            if current_id in visited:
                errors.append(
                    f"{conversation.conversation_id}: circular root reference detected"
                )
                break

            visited.add(current_id)
            current = by_id[current_id]
            next_id = current.root_conversation_id

            if next_id is None:
                break

            if next_id == current_id:
                errors.append(
                    f"{current_id}: self-referential root is not allowed"
                )
                break

            current_id = next_id

    return errors


def validate_dataset(
    conversations: list[ConversationRecord],
    submissions: list[AnnotatorSubmission],
    adjudications: list[AdjudicationRecord],
    split_assignments: dict[str, str],
) -> list[str]:
    """Validate a complete dataset and its annotation/split assignments."""

    errors: list[str] = []

    conversation_ids = [item.conversation_id for item in conversations]

    if len(conversation_ids) != len(set(conversation_ids)):
        errors.append("Duplicate conversation IDs after normalization")

    root_errors = validate_root_integrity(conversations)
    errors.extend(root_errors)

    # Related conversations must never cross dataset partitions.
    # Reuse the exact grouping logic used by split_conversations().
    if (
        len(conversation_ids) == len(set(conversation_ids))
        and not root_errors
        and set(split_assignments) == set(conversation_ids)
    ):
        for group in build_conversation_groups(conversations):
            group_splits = {
                split_assignments[conversation_id]
                for conversation_id in group
            }

            if len(group_splits) > 1:
                errors.append(
                    "Dataset split leakage: related conversations "
                    f"{sorted(group)} span partitions "
                    f"{sorted(group_splits)}"
                )

    conversation_lookup = {
        item.conversation_id: item for item in conversations
    }

    submissions_by_conversation: dict[str, list] = defaultdict(list)
    adjudications_by_conversation: dict[str, list] = defaultdict(list)

    for submission in submissions:
        submissions_by_conversation[submission.conversation_id].append(submission)

        if submission.conversation_id not in conversation_lookup:
            errors.append(
                f"Submission references missing conversation "
                f"{submission.conversation_id}"
            )

    for adjudication in adjudications:
        adjudications_by_conversation[adjudication.conversation_id].append(adjudication)

        if adjudication.conversation_id not in conversation_lookup:
            errors.append(
                f"Adjudication references missing conversation "
                f"{adjudication.conversation_id}"
            )

    if set(split_assignments) != set(conversation_ids):
        missing = set(conversation_ids) - set(split_assignments)
        extra = set(split_assignments) - set(conversation_ids)

        if missing:
            errors.append(f"Missing split assignments: {sorted(missing)}")

        if extra:
            errors.append(f"Unknown split assignment IDs: {sorted(extra)}")

    for conversation in conversations:
        split = split_assignments.get(conversation.conversation_id)

        if split is None:
            continue

        errors.extend(
            validate_conversation(
                conversation,
                submissions_by_conversation[conversation.conversation_id],
                adjudications_by_conversation[conversation.conversation_id],
                split,
            )
        )

    return errors


def build_configured_windows(
    conversation: ConversationRecord,
    config: Optional[dict[str, Any]] = None,
) -> list[list[MessageRecord]]:
    """Build non-system message windows using validated ml/data/config.json parameters."""
    cfg = config if config is not None else load_config()
    cfg_errors = validate_config(cfg)
    if cfg_errors:
        raise ValueError(f"Invalid ML configuration: {'; '.join(cfg_errors)}")
    windowing = cfg["windowing"]
    return build_message_windows(
        conversation.messages,
        window_size=windowing["window_size"],
        stride=windowing["stride"],
        exclude_system_messages=windowing["exclude_system_messages"],
    )
