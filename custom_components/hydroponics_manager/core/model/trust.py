"""Feedback reports and the web of trust (participant keys, trust statements). Private keys never live here."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .common import Record

__all__ = [
    "FeedbackContext",
    "FeedbackReport",
    "FeedbackStatus",
    "FeedbackTransport",
    "FeedbackValue",
    "ParticipantKey",
    "Suitability",
    "TrustStatement",
    "ValueRating",
]


class ValueRating(StrEnum):
    """How a target value fits in practice."""

    FITS = "fits"
    TOO_HIGH = "too_high"
    TOO_LOW = "too_low"


class Suitability(StrEnum):
    """Suitability of a crop in the reporter's setup."""

    VERY_GOOD = "very_good"
    GOOD = "good"
    MODERATE = "moderate"
    POOR = "poor"
    VERY_BAD = "very_bad"


class FeedbackTransport(StrEnum):
    """How the report is delivered."""

    PREFILLED_ISSUE_LINK = "prefilled_issue_link"
    GITHUB_API = "github_api"


class FeedbackStatus(StrEnum):
    """Lifecycle of a report."""

    DRAFT = "draft"
    SIGNED = "signed"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


@dataclass(slots=True, kw_only=True)
class FeedbackValue:
    """Rating of one registry value (the value as it was in the registry version)."""

    registry_value_id: str
    quantity: str = ""  # e.g. "ph", "ec"
    minimum: float | None = None  # internal units
    maximum: float | None = None
    rating: ValueRating = ValueRating.FITS


@dataclass(slots=True, kw_only=True)
class FeedbackContext:
    """Optional coarse context; no exact location, no personal data."""

    system_type: str | None = None
    container_type: str | None = None
    season: str | None = None
    climate_zone: str | None = None
    yield_kg: float | None = None


@dataclass(slots=True, kw_only=True)
class FeedbackReport(Record):
    """User feedback on registry target values for one crop and phase."""

    crop_id: str | None = None
    phase_id: str | None = None
    registry_version: str | None = None
    values: tuple[FeedbackValue, ...] = ()
    suitability: Suitability | None = None
    context: FeedbackContext | None = None
    comment: str | None = None
    signature: str | None = None
    transport: FeedbackTransport = FeedbackTransport.PREFILLED_ISSUE_LINK
    status: FeedbackStatus = FeedbackStatus.DRAFT


@dataclass(slots=True, kw_only=True)
class ParticipantKey(Record):
    """Public key of a participant, bound to a GitHub account."""

    public_key: str = ""  # Ed25519, encoded text
    github_account: str = ""
    registered_at: datetime | None = None
    revoked: bool = False


@dataclass(slots=True, kw_only=True)
class TrustStatement(Record):
    """Signed statement of an issuer about a recipient (both identified by public key)."""

    issuer: str = ""
    recipient: str = ""
    level: int = 0
    issued_at: datetime | None = None
    signature: str | None = None
    revoked: bool = False
