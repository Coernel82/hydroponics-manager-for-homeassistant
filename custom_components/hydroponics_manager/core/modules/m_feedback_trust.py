"""Module M "Rueckmeldungen und Vertrauensnetz" (spec section 5, M).

Stage: V2. (Signed-release verification is V1 but lives in ``core/registry``, not here.)

Fill order: after the V1 sections; first report preview/submit, then trust path evaluation, then
community statistics. This is a dummy: every operation returns ``Result.not_implemented``,
sends nothing and never reports "trusted".
"""

from __future__ import annotations

from dataclasses import dataclass

from ..status import Result
from .base import FunctionModule, ModuleInfo, Stage


@dataclass(frozen=True, slots=True)
class ReportPreview:
    """What would be sent: the compact text and the prefilled issue URL (no precise location, no personal data)."""

    title: str
    body: str
    url: str


@dataclass(frozen=True, slots=True)
class TrustPath:
    """Chain of trust from the maintainer anchor to a participant."""

    trusted: bool
    depth: int
    chain: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CommunityStatistics:
    """Feedback statistics per crop, separated into trusted and unconfirmed."""

    confirmations_trusted: int
    deviations_trusted: int
    confirmations_unconfirmed: int
    deviations_unconfirmed: int


class FeedbackTrustModule(FunctionModule):
    """Feedback and chain-of-trust module (dummy)."""

    info = ModuleInfo(
        code="M",
        key="feedback_trust",
        stage=Stage.V2,
        operations=("preview_report", "submit_report", "trust_path", "community_statistics"),
    )

    def preview_report(self, report_id: str) -> Result[ReportPreview]:
        """Build the preview of a feedback report before sending.

        Future: compact text and prefilled GitHub issue-form URL from a ``FeedbackReport``
        (values rated per crop/phase, suitability, optional context, comment); own notes are never
        included. Spec section M "Rueckmeldung aus der Software" / "Uebermittlung ohne zentralen Server".
        """
        return Result.not_implemented("M_feedback_trust.preview_report")

    def submit_report(self, report_id: str) -> Result[str]:
        """Sign and hand over a reviewed report; returns the issue link or issue reference.

        Future: only on explicit user request after preview; Ed25519 signature with the local key;
        uses the ``FeedbackChannel`` interface (prefilled issue link by default, optional token
        submit). Spec section M "Uebermittlung ohne zentralen Server".
        """
        return Result.not_implemented("M_feedback_trust.submit_report")

    def trust_path(self, participant_id: str) -> Result[TrustPath]:
        """Evaluate the trust path from the maintainer anchor to a participant key.

        Future: signed trust statements, limited depth set by the maintainer, revocation honoured.
        Spec section M "Vertrauensnetz (Chain of Trust)".
        """
        return Result.not_implemented("M_feedback_trust.trust_path")

    def community_statistics(self, crop_id: str, phase_id: str) -> Result[CommunityStatistics]:
        """Return the community statistics shown next to a target value.

        Future: counts of confirmations and deviations plus suitability rating, trusted vs.
        unconfirmed, read from the pinned registry data (``RegistrySource``); evidence grade
        "Erfahrungswert Community (n = ...)". Spec section M "Automatische Verarbeitung in GitHub".
        """
        return Result.not_implemented("M_feedback_trust.community_statistics")

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        return {
            "preview_report": self.preview_report("probe"),
            "submit_report": self.submit_report("probe"),
            "trust_path": self.trust_path("probe"),
            "community_statistics": self.community_statistics("probe", "probe"),
        }
