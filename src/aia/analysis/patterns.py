"""Deterministic observations over the collected sample, not authenticity scores."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import combinations

from aia.models import EvidenceRecord


def normalize_text(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def text_similarity(first: str, second: str) -> float:
    left, right = normalize_text(first), normalize_text(second)
    if not left or not right:
        return 0.0
    # Bound expensive comparisons and disable the length-dependent autojunk heuristic.
    return SequenceMatcher(None, left[:4000], right[:4000], autojunk=False).ratio()


@dataclass(frozen=True, slots=True)
class ParticipationPattern:
    account_keys: tuple[str, ...]
    discussion_keys: tuple[str, ...]
    evidence_ids: tuple[str, ...]


def participation_patterns(records: tuple[EvidenceRecord, ...], targets: set[str],
                           limit: int = 30) -> tuple[ParticipationPattern, ...]:
    """Find repeated observed groups, including overlapping subsets, without enumerating 2^N sets.

    This is candidate generation, not an exhaustive frequent-itemset mining algorithm.
    The pair and discussion-intersection candidates cover common small-group cases.
    """
    participation: dict[str, dict[str, str]] = defaultdict(dict)
    for record in records:
        account = record.comment.account_key
        if account in targets:
            participation[record.comment.discussion_key].setdefault(account, record.evidence_id)
    groups = [set(accounts) for accounts in participation.values()]
    candidates: set[frozenset[str]] = set()
    for group in groups:
        candidates.update(frozenset(pair) for pair in combinations(sorted(group), 2))
    for left, right in combinations(groups, 2):
        shared = left & right
        if len(shared) >= 2:
            candidates.add(frozenset(shared))
    patterns = []
    for group in candidates:
        discussions = tuple(sorted(d for d, participants in participation.items()
                                   if group <= participants.keys()))
        if len(discussions) < 2:
            continue
        accounts = tuple(sorted(group))
        ids = tuple(participation[d][a] for d in discussions for a in accounts)
        patterns.append(ParticipationPattern(accounts, discussions, ids))
    # Prefer a larger group over a redundant subset supported by the same discussions.
    patterns.sort(key=lambda p: (-len(p.discussion_keys), -len(p.account_keys),
                                 p.account_keys, p.discussion_keys))
    result: list[ParticipationPattern] = []
    for pattern in patterns:
        if any(pattern.discussion_keys == old.discussion_keys
               and set(pattern.account_keys) <= set(old.account_keys) for old in result):
            continue
        result.append(pattern)
        if len(result) == limit:
            break
    return tuple(result)


def repeated_statements(records: tuple[EvidenceRecord, ...]) -> list[tuple[EvidenceRecord, ...]]:
    groups: dict[str, list[EvidenceRecord]] = defaultdict(list)
    for record in records:
        normalized = normalize_text(record.comment.text)
        # A short greeting or common phrase is not a useful repetition candidate.
        if len(normalized) >= 30 and len(normalized.split()) >= 6:
            groups[normalized].append(record)
    return [tuple(group) for group in groups.values()
            if len({record.comment.discussion_key for record in group}) >= 2]


def reply_interactions(records: tuple[EvidenceRecord, ...], targets: set[str], limit=100):
    """Observed direct replies among selected accounts; timing is measured, not inferred."""
    by_id = {(r.comment.discussion_id,r.comment.native_id):r for r in records}
    result = []
    for r in records:
        c = r.comment
        parent = by_id.get((c.discussion_id,c.parent_id))
        if not parent or c.account_key not in targets or parent.comment.account_key not in targets or c.account_key==parent.comment.account_key:
            continue
        earlier = parent.comment.published_at
        delay = (c.published_at-earlier).total_seconds() if c.published_at and earlier else None
        result.append({'video':c.discussion_key,'reply_account':c.account_key,'parent_account':parent.comment.account_key,
                       'reply_id':r.evidence_id,'parent_id':parent.evidence_id,'delay_seconds':delay})
        if len(result)>=limit:
            break
    return result
