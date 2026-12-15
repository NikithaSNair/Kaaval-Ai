import pytest

from ml.data.schemas import ConversationRecord, MessageRecord
from ml.data.split import (
    build_conversation_groups,
    split_conversations,
)


def make_conversation(
    conversation_id,
    template_family=None,
    root_conversation_id=None,
):
    return ConversationRecord(
        conversation_id=conversation_id,
        target_actor_id="ACTOR_1",
        template_family=template_family,
        root_conversation_id=root_conversation_id,
        messages=[
            MessageRecord(
                message_id=f"MSG_{conversation_id}",
                speaker_id="ACTOR_1",
                content="MSG_PLACEHOLDER",
            )
        ],
    )


def test_shared_template_family_stays_together():
    conversations = [
        make_conversation("C1", template_family="FAMILY_A"),
        make_conversation("C2", template_family="FAMILY_A"),
        make_conversation("C3", template_family="FAMILY_B"),
    ]

    groups = build_conversation_groups(conversations)

    group_for = {
        conversation_id: index
        for index, group in enumerate(groups)
        for conversation_id in group
    }

    assert group_for["C1"] == group_for["C2"]
    assert group_for["C1"] != group_for["C3"]


def test_root_and_child_stay_together():
    conversations = [
        make_conversation("ROOT"),
        make_conversation("CHILD", root_conversation_id="ROOT"),
        make_conversation("OTHER"),
    ]

    groups = build_conversation_groups(conversations)

    group_for = {
        conversation_id: index
        for index, group in enumerate(groups)
        for conversation_id in group
    }

    assert group_for["ROOT"] == group_for["CHILD"]
    assert group_for["ROOT"] != group_for["OTHER"]


def test_transitive_relationships_form_one_group():
    conversations = [
        make_conversation("C1", template_family="FAMILY_A"),
        make_conversation("C2", template_family="FAMILY_A"),
        make_conversation("C3", root_conversation_id="C2"),
    ]

    groups = build_conversation_groups(conversations)

    assert len(groups) == 1
    assert set(groups[0]) == {"C1", "C2", "C3"}


def test_missing_root_is_rejected():
    conversations = [
        make_conversation("CHILD", root_conversation_id="MISSING"),
        make_conversation("C2"),
        make_conversation("C3"),
    ]

    with pytest.raises(ValueError, match="missing root"):
        build_conversation_groups(conversations)


def test_circular_root_is_rejected():
    conversations = [
        make_conversation("C1", root_conversation_id="C2"),
        make_conversation("C2", root_conversation_id="C1"),
        make_conversation("C3"),
    ]

    with pytest.raises(ValueError, match="Circular root"):
        build_conversation_groups(conversations)


def test_duplicate_conversation_ids_are_rejected():
    conversations = [
        make_conversation("C1"),
        make_conversation("C1"),
        make_conversation("C2"),
    ]

    with pytest.raises(ValueError, match="Duplicate"):
        build_conversation_groups(conversations)


def test_same_seed_produces_same_assignments():
    conversations = [
        make_conversation(f"C{i}")
        for i in range(12)
    ]

    first = split_conversations(conversations, seed=42)
    second = split_conversations(conversations, seed=42)

    assert first == second


def test_all_three_partitions_are_non_empty():
    conversations = [
        make_conversation(f"C{i}")
        for i in range(12)
    ]

    assignments = split_conversations(conversations, seed=42)

    assert set(assignments.values()) == {"train", "dev", "test"}


def test_too_few_independent_groups_are_rejected():
    conversations = [
        make_conversation("C1", template_family="FAMILY_A"),
        make_conversation("C2", template_family="FAMILY_A"),
    ]

    with pytest.raises(ValueError, match="At least three"):
        split_conversations(conversations)
