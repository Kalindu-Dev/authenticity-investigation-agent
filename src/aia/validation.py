"""Validate provenance and coverage; semantic truth still requires review."""

from aia.errors import EvidenceError
from aia.models import (
    AccountAssessment, Citation, CollectiveAssessment, Confidence, Finding, ReviewLevel,
)
from aia.state import EvidenceStore


def _nonempty(value: str, label: str, maximum: int = 4000) -> None:
    if not value.strip() or len(value) > maximum:
        raise EvidenceError(f"{label} must contain 1–{maximum} characters")


def _citations(citations: list[Citation], store: EvidenceStore, allowed: set[str],
               visible: set[str] | None = None) -> set[tuple[str, str]]:
    if not citations or len(citations) > 150:
        raise EvidenceError("Each finding must cite 1–150 evidence records")
    observed: set[tuple[str, str]] = set()
    for citation in citations:
        if visible is not None and citation.evidence_id not in visible:
            raise EvidenceError("Finding cites evidence not supplied to this execution")
        record = store.evidence(citation.evidence_id)
        if record.comment.account_key not in allowed:
            raise EvidenceError("Finding cites a comment outside the authorized target set")
        _nonempty(citation.quote, "Evidence quotation", 2000)
        if citation.quote not in record.comment.text:
            raise EvidenceError(f"Quotation does not match evidence {citation.evidence_id}")
        observed.add((record.comment.account_key, record.comment.discussion_key))
    return observed


def validate_finding(finding: Finding, store: EvidenceStore, allowed: set[str],
                     visible: set[str] | None = None) -> None:
    _nonempty(finding.observation, "Observation")
    _nonempty(finding.interpretation, "Interpretation")
    _citations(finding.citations, store, allowed, visible)


def validate_account(assessment: AccountAssessment, target: str, store: EvidenceStore,
                     visible: set[str] | None = None) -> None:
    if assessment.account_key != target:
        raise EvidenceError("Account assessment is for a different target")
    _nonempty(assessment.summary, "Assessment summary")
    if len(assessment.findings) > 20:
        raise EvidenceError("Account assessment exceeds the finding limit")
    if assessment.review_level in {ReviewLevel.STRONG, ReviewLevel.MODERATE, ReviewLevel.WEAK} \
            and not assessment.findings:
        raise EvidenceError("A concerning assessment must include evidence-backed findings")
    if assessment.review_level == ReviewLevel.INSUFFICIENT and assessment.confidence == Confidence.HIGH:
        raise EvidenceError("Insufficient evidence cannot have high assessment confidence")
    for finding in assessment.findings:
        validate_finding(finding, store, {target}, visible)


def validate_collective(assessment: CollectiveAssessment, targets: set[str], store: EvidenceStore,
                        visible: set[str] | None = None) -> None:
    _nonempty(assessment.summary, "Collective summary")
    if len(assessment.findings) > 30:
        raise EvidenceError("Collective assessment exceeds the finding limit")
    for finding in assessment.findings:
        _nonempty(finding.observation, "Collective observation")
        _nonempty(finding.interpretation, "Collective interpretation")
        accounts, discussions = set(finding.account_keys), set(finding.discussion_keys)
        if len(accounts) < 2 or not accounts <= targets:
            raise EvidenceError("Collective finding must concern at least two selected accounts")
        if len(discussions) < 2 or len(discussions) != len(finding.discussion_keys):
            raise EvidenceError("Collective finding must identify at least two distinct discussions")
        if len(accounts) != len(finding.account_keys):
            raise EvidenceError("Collective finding contains duplicate accounts")
        observed = _citations(finding.citations, store, accounts, visible)
        # Every claimed group member must be evidenced in every claimed discussion.
        if observed != {(a, d) for a in accounts for d in discussions}:
            raise EvidenceError("Collective citations do not establish all claimed participation")
