"""Leakage-safe dataset splitting by conversation family and root."""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Sequence

from .schemas import ConversationRecord


CONFIG_PATH = Path(__file__).with_name("config.json")
PARTITIONS = ("train", "dev", "test")


class UnionFind:
    """Disjoint-set structure for grouping related conversations."""

    def __init__(self, items: Sequence[str]) -> None:
        self.parent = {item: item for item in items}
        self.rank = {item: 0 for item in items}

    def find(self, item: str) -> str:
        if item not in self.parent:
            raise ValueError(f"Unknown conversation ID: {item}")

        if self.parent[item] != item:
            self.parent[item] = self.find(self.parent[item])

        return self.parent[item]

    def union(self, first: str, second: str) -> None:
        root_a = self.find(first)
        root_b = self.find(second)

        if root_a == root_b:
            return

        if self.rank[root_a] < self.rank[root_b]:
            root_a, root_b = root_b, root_a

        self.parent[root_b] = root_a

        if self.rank[root_a] == self.rank[root_b]:
            self.rank[root_a] += 1


def _load_split_config() -> dict:
    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        config = json.load(file)

    split_config = config["split"]
    ratios = split_config["ratios"]

    if set(ratios) != set(PARTITIONS):
        raise ValueError("Split ratios must define train, dev and test")

    if any(
        not isinstance(value, (int, float)) or value <= 0
        for value in ratios.values()
    ):
        raise ValueError("All split ratios must be positive numbers")

    if abs(sum(ratios.values()) - 1.0) > 1e-9:
        raise ValueError("Split ratios must sum to 1")

    if not split_config.get("keep_groups_intact", False):
        raise ValueError("Conversation groups must remain intact")

    if not split_config.get("all_partitions_non_empty", False):
        raise ValueError("All partitions must be configured as non-empty")

    return config


def _effective_root_ids(
    conversations: Sequence[ConversationRecord],
) -> dict[str, str]:
    """Resolve each conversation to the terminal root in its chain."""

    by_id = {item.conversation_id: item for item in conversations}

    if len(by_id) != len(conversations):
        raise ValueError("Duplicate conversation IDs")

    resolved: dict[str, str] = {}

    for conversation in conversations:
        current_id = conversation.conversation_id
        visited: set[str] = set()

        while True:
            if current_id in visited:
                raise ValueError(
                    f"Circular root reference involving {current_id!r}"
                )

            visited.add(current_id)

            current = by_id.get(current_id)
            if current is None:
                raise ValueError(
                    f"Missing root conversation {current_id!r}"
                )

            next_id = current.root_conversation_id

            if next_id is None:
                resolved[conversation.conversation_id] = current_id
                break

            if next_id not in by_id:
                raise ValueError(
                    f"{conversation.conversation_id}: "
                    f"missing root conversation {next_id!r}"
                )

            current_id = next_id

    return resolved


def build_conversation_groups(
    conversations: Sequence[ConversationRecord],
) -> list[list[str]]:
    """Group conversations sharing a template family or effective root."""

    if not conversations:
        raise ValueError("Cannot split an empty conversation dataset")

    conversation_ids = [item.conversation_id for item in conversations]

    if len(conversation_ids) != len(set(conversation_ids)):
        raise ValueError("Duplicate conversation IDs")

    effective_roots = _effective_root_ids(conversations)
    union_find = UnionFind(conversation_ids)

    family_owner: dict[str, str] = {}
    root_owner: dict[str, str] = {}

    for conversation in conversations:
        cid = conversation.conversation_id

        if conversation.template_family is not None:
            family = conversation.template_family

            if family in family_owner:
                union_find.union(cid, family_owner[family])
            else:
                family_owner[family] = cid

        effective_root = effective_roots[cid]

        if effective_root in root_owner:
            union_find.union(cid, root_owner[effective_root])
        else:
            root_owner[effective_root] = cid

    groups: dict[str, list[str]] = defaultdict(list)

    for cid in conversation_ids:
        groups[union_find.find(cid)].append(cid)

    return list(groups.values())


def split_conversations(
    conversations: Sequence[ConversationRecord],
    seed: int | None = None,
) -> dict[str, str]:
    """Return conversation_id -> train/dev/test assignment."""

    config = _load_split_config()
    ratios = config["split"]["ratios"]

    if seed is None:
        seed = config["random_seed"]

    groups = build_conversation_groups(conversations)

    if len(groups) < len(PARTITIONS):
        raise ValueError(
            "At least three independent conversation groups are required "
            "to keep train, dev and test non-empty"
        )

    rng = random.Random(seed)
    rng.shuffle(groups)

    # Largest groups are assigned first to reduce imbalance.
    groups.sort(key=len, reverse=True)

    total = len(conversations)
    targets = {
        partition: total * ratios[partition]
        for partition in PARTITIONS
    }
    assigned_counts = {partition: 0 for partition in PARTITIONS}

    assignments: dict[str, str] = {}

    for group in groups:
        # Select the partition furthest below its proportional target.
        partition = max(
            PARTITIONS,
            key=lambda name: (
                (targets[name] - assigned_counts[name])
                / targets[name]
            ),
        )

        for conversation_id in group:
            assignments[conversation_id] = partition

        assigned_counts[partition] += len(group)

    if set(assignments) != {
        conversation.conversation_id for conversation in conversations
    }:
        raise RuntimeError("Split assignment did not cover every conversation")

    if any(
        not any(value == partition for value in assignments.values())
        for partition in PARTITIONS
    ):
        raise RuntimeError("A dataset partition is empty")

    return assignments
