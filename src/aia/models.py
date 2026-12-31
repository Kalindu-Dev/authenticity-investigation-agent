"""Normalized source records and evidence-backed output contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Platform(StrEnum):
    YOUTUBE = "youtube"


class SourceMode(StrEnum):
    SYNTHETIC = "synthetic"
    AUTHORIZED_EXPORT = "authorized_export"
    LIVE = "live"


class ReviewLevel(StrEnum):
    STRONG = "strong grounds for review"
    MODERATE = "moderate grounds for review"
    WEAK = "weak grounds for review"
    NONE = "no concerning evidence observed"
    INSUFFICIENT = "insufficient evidence"


class Confidence(StrEnum):
    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


class Signal(StrEnum):
    REPETITION = "repeated text"
    RECOMMENDATION = "recurring recommendation"
    INCONSISTENCY = "apparent inconsistency"
    TIMING = "temporal concentration"
    PARTICIPATION = "observed co-participation"
    INTERACTION = "observed direct interaction"
    ALIGNMENT = "observed semantic alignment"
    CROSS_SUBJECT = "cross-subject group pattern"
    DISCLOSURE = "explicit disclosure"
    COUNTEREVIDENCE = "counterevidence"
    OTHER = "other observation"


# Identifiers remain opaque, but the separator is reserved for platform-qualified keys.
NativeID = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_.-]+$")]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def validate_source_url(value: str, platform: Platform, synthetic: bool = False) -> None:
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise ValueError("Invalid source URL") from exc
    hosts = {
        Platform.YOUTUBE: {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"},
    }
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
        or host not in (hosts[platform] | ({"example.invalid"} if synthetic else set()))
    ):
        raise ValueError("Source URL must use HTTPS and an approved platform host")

#Information about the author of a comment
class Account(Record):
    platform: Platform
    native_id: NativeID
    display_name: str = Field(min_length=1, max_length=300)
    handle: str | None = Field(default=None, max_length=300)

    @property
    def key(self) -> str:
        return f"{self.platform.value}:{self.native_id}"

#Information about a Reddit post or YouTube video
class Discussion(Record):
    platform: Platform
    native_id: NativeID
    title: str = Field(min_length=1, max_length=1000)
    description: str = Field(default="", max_length=30_000)
    source_url: str = Field(max_length=2000)
    published_at: datetime | None = None
    community: str | None = Field(default=None, max_length=500)
    channel_id: NativeID | None = None
    thumbnail_url: str | None = None
    like_count: int | None = None
    comment_count: int | None = None

    @property
    def key(self) -> str:
        return f"{self.platform.value}:{self.native_id}"

#An individual comment or reply
class Comment(Record):
    platform: Platform
    native_id: NativeID
    discussion_id: NativeID
    author: Account | None = None
    text: str = Field(min_length=1, max_length=30_000)
    source_url: str = Field(max_length=2000)
    direct_link: bool = True
    published_at: datetime | None = None
    parent_id: NativeID | None = None
    score: int | None = None
    rank: int = Field(ge=0)

    @property
    def key(self) -> str:
        return f"{self.platform.value}:comment:{self.native_id}"

    @property
    def discussion_key(self) -> str:
        return f"{self.platform.value}:{self.discussion_id}"

    @property
    def account_key(self) -> str | None:
        return self.author.key if self.author else None

    @field_validator("published_at")
    @classmethod
    def timezone_required(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("Timestamps must include a timezone")
        return value

    @model_validator(mode="after")
    def consistent_author(self) -> Comment:
        if self.author and self.author.platform != self.platform:
            raise ValueError("Comment and author must belong to the same platform")
        if self.parent_id == self.native_id:
            raise ValueError("A comment cannot be its own parent")
        return self

#One discussion together with its comments and collection metadata
class DiscussionBundle(Record):
    discussion: Discussion
    comments: tuple[Comment, ...]
    collected_at: datetime = Field(default_factory=utc_now)
    complete: bool = False
    limitations: tuple[str, ...] = ()

    @model_validator(mode="after")
    def check_references(self) -> DiscussionBundle:
        seen: set[str] = set()
        for comment in self.comments:
            if comment.discussion_key != self.discussion.key:
                raise ValueError("Comment belongs to a different discussion")
            if comment.key in seen:
                raise ValueError("Duplicate comment in discussion")
            seen.add(comment.key)
        if self.collected_at.utcoffset() is None:
            raise ValueError("Collection time must include a timezone")
        return self

#An entire imported collection of discussions
class Dataset(Record):
    version: int = Field(default=1, ge=1, le=1)
    source_mode: SourceMode
    discussions: tuple[DiscussionBundle, ...] = Field(min_length=1, max_length=100)
    provenance: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def check_dataset(self) -> Dataset:
        if self.source_mode == SourceMode.LIVE:
            raise ValueError("Imported datasets cannot claim live collection")
        discussions: set[str] = set()
        comments: set[str] = set()
        for bundle in self.discussions:
            if bundle.discussion.key in discussions:
                raise ValueError("Duplicate discussion in dataset")
            discussions.add(bundle.discussion.key)
            synthetic = self.source_mode == SourceMode.SYNTHETIC
            validate_source_url(bundle.discussion.source_url, bundle.discussion.platform, synthetic)
            for comment in bundle.comments:
                validate_source_url(comment.source_url, comment.platform, synthetic)
                if comment.key in comments:
                    raise ValueError("Duplicate comment ID across discussions")
                comments.add(comment.key)
        return self


class Citation(Record):
    evidence_id: str
    quote: str


class Finding(Record):
    signal: Signal
    observation: str
    interpretation: str
    citations: list[Citation]
    limitations: list[str]


class FactualClaim(Record):
    claim: str
    citations: list[Citation]


class AccountAssessment(Record):
    account_key: str
    review_level: ReviewLevel
    confidence: Confidence
    summary: str
    findings: list[Finding]
    limitations: list[str]
    qualifying: Literal['yes','no','undetermined'] = 'undetermined'
    factual_claims: list[FactualClaim] = Field(default_factory=list)


class CollectiveFinding(Record):
    signal: Signal
    account_keys: list[str]
    discussion_keys: list[str]
    observation: str
    interpretation: str
    citations: list[Citation]
    limitations: list[str]


class CollectiveAssessment(Record):
    summary: str
    findings: list[CollectiveFinding]
    limitations: list[str]

#A wrapper around a collected comment that makes it individually referenceable as evidence
class EvidenceRecord(Record):
    evidence_id: str
    comment: Comment
    collected_at: datetime




class AccountFindingRepair(Record):
    findings: list[Finding]


class CollectiveFindingRepair(Record):
    findings: list[CollectiveFinding]
