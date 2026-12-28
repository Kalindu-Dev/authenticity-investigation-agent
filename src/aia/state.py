"""Reusable evidence records and job-local storage."""
from aia.errors import BudgetExceeded, EvidenceError
from aia.models import EvidenceRecord, validate_source_url


class EvidenceStore:
    def __init__(self, settings, synthetic=False):
        self.settings, self.synthetic = settings, synthetic
        self._bundles, self._evidence = {},{}
    def add(self, bundle):
        key = bundle.discussion.key
        previous = self._bundles.get(key)
        if previous and previous.discussion.native_id != bundle.discussion.native_id:
            raise EvidenceError('Discussion mismatch')
        merged = {c.key:c for c in previous.comments} if previous else {}
        for c in bundle.comments:
            existing = self._evidence.get(c.key)
            if existing and existing.comment.discussion_key != key:
                raise EvidenceError('Duplicate comment identifier across discussions')
            validate_source_url(c.source_url,c.platform,self.synthetic)
            merged.setdefault(c.key,c)
        additions = [c for k,c in merged.items() if k not in self._evidence]
        if (not previous and len(self._bundles) >= self.settings.max_videos) or len(self._evidence)+len(additions)>self.settings.max_evidence:
            raise BudgetExceeded('Evidence storage allowance exhausted')
        validate_source_url(bundle.discussion.source_url,bundle.discussion.platform,self.synthetic)
        bundle = bundle.model_copy(update={'comments':tuple(merged.values())})
        self._bundles[key] = bundle
        self._evidence.update({c.key:EvidenceRecord(evidence_id=c.key,comment=c,collected_at=bundle.collected_at) for c in additions})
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
