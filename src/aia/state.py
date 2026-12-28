"""Reusable evidence records and job-local storage."""
from aia.errors import BudgetExceeded, EvidenceError
from aia.models import EvidenceRecord, validate_source_url


class EvidenceStore:
    def __init__(self, settings, synthetic=False):
        self.settings, self.synthetic = settings, synthetic
        self._bundles, self._evidence = {},{}
    def add(self, bundle):
        key = bundle.discussion.key
        if key in self._bundles:
            return self._bundles[key]
        if len(self._bundles) >= self.settings.max_videos or len(self._evidence)+len(bundle.comments)>self.settings.max_evidence:
            raise BudgetExceeded('Evidence storage allowance exhausted')
        validate_source_url(bundle.discussion.source_url,bundle.discussion.platform,self.synthetic)
        for comment in bundle.comments:
            validate_source_url(comment.source_url,comment.platform,self.synthetic)
            if comment.key in self._evidence:
                raise EvidenceError('Duplicate comment identifier across discussions')
        self._bundles[key] = bundle
        self._evidence.update({c.key:EvidenceRecord(evidence_id=c.key,comment=c,collected_at=bundle.collected_at) for c in bundle.comments})
        return bundle
    def evidence(self, evidence_id):
        if evidence_id not in self._evidence:
            raise EvidenceError('Unknown evidence reference')
        return self._evidence[evidence_id]
    def records(self, accounts=None, discussion=None):
        return tuple(r for r in self._evidence.values() if (accounts is None or r.comment.account_key in accounts)
            and (discussion is None or r.comment.discussion_key == discussion))
    def bundles(self):
        return tuple(self._bundles.values())
    def get(self, identifier):
        return self._bundles.get('youtube:'+identifier)
