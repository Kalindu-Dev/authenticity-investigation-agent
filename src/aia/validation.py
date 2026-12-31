"""Validate provenance and coverage; semantic truth still requires review."""

from aia.errors import EvidenceError
from aia.models import (
    AccountAssessment, Citation, CollectiveAssessment, Confidence, Finding, ReviewLevel, Signal,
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
    if len(assessment.factual_claims)>12:raise EvidenceError('Too many factual claims')
    for claim in assessment.factual_claims:
        _nonempty(claim.claim,'Factual claim',1000)
        _citations(claim.citations,store,{target},visible)
    if assessment.qualifying=='yes' and not assessment.findings and not assessment.factual_claims:
        raise EvidenceError('Qualifying finding requires cited evidence')
    for finding in assessment.findings:
        validate_finding(finding, store, {target}, visible)


def validate_collective(assessment: CollectiveAssessment, targets: set[str], store: EvidenceStore,
                        visible: set[str] | None = None) -> None:
    _nonempty(assessment.summary, "Collective summary")
    if len(assessment.findings) > 30:
        raise EvidenceError("Collective assessment exceeds the finding limit")
    for index, finding in enumerate(assessment.findings,1):
        try:
            _nonempty(finding.observation, "Collective observation")
            _nonempty(finding.interpretation, "Collective interpretation")
            accounts, discussions = set(finding.account_keys), set(finding.discussion_keys)
            if len(accounts)<2 or not accounts<=targets or len(accounts)!=len(finding.account_keys):
                raise EvidenceError('Declare at least two distinct supplied target account keys')
            if not discussions or len(discussions)!=len(finding.discussion_keys):
                raise EvidenceError('Declare distinct discussion keys (use exact youtube:VIDEO keys)')
            observed=_citations(finding.citations,store,accounts,visible)
            if {a for a,_ in observed}!=accounts or {d for _,d in observed}!=discussions:
                raise EvidenceError('Citations must support every declared account and discussion, and no undeclared discussion')
            if finding.signal in {Signal.PARTICIPATION,Signal.CROSS_SUBJECT}:
                # Recurring group participation across discussions needs the full grid.
                if len(discussions)<2:
                    raise EvidenceError('Recurring co-participation/cross-subject group findings need at least two distinct discussions; use another supported observation or omit this finding')
                if observed!={(a,d) for a in accounts for d in discussions}:
                    raise EvidenceError('Recurring group finding needs a cited comment for every claimed account in every claimed discussion')
            if finding.signal==Signal.INTERACTION:
                # Require actual reply edges among the cited statements, not merely co-occurrence.
                rows=[store.evidence(c.evidence_id).comment for c in finding.citations]
                by_id={(c.discussion_key,c.native_id):c for c in rows}
                linked_accounts=set(); linked_discussions=set()
                for c in rows:
                    parent=by_id.get((c.discussion_key,c.parent_id))
                    if parent and parent.account_key!=c.account_key:
                        linked_accounts.update((parent.account_key,c.account_key))
                        linked_discussions.add(c.discussion_key)
                if linked_accounts!=accounts or linked_discussions!=discussions:
                    raise EvidenceError('Direct interaction requires cited parent and reply statements linking all declared accounts and discussions')
            if finding.signal==Signal.TIMING:
                timed={store.evidence(c.evidence_id).comment.account_key for c in finding.citations
                       if store.evidence(c.evidence_id).comment.published_at is not None}
                if timed!=accounts:
                    raise EvidenceError('Timing observation requires a cited timestamped comment for every declared account')
            # Other observations require exact provenance and complete declared scope,
            # not a fictitious Cartesian co-participation grid. Semantic validity
            # still requires review; this validator cannot establish coordination.
        except EvidenceError as exc:
            raise EvidenceError(f'Collective finding {index} ({finding.signal}): {exc}') from exc
