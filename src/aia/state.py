"""Reusable evidence records and job-local storage."""
from aia.errors import BudgetExceeded, EvidenceError
from aia.models import EvidenceRecord, validate_source_url


class EvidenceStore:
    def __init__(self, settings, synthetic=False, index=None):
        self.settings, self.synthetic = settings, synthetic
        self._bundles, self._evidence = {},{}
        self._by_account,self._by_discussion={},{}
        self._account_discussion_counts={}
        self.index=index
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
        records=[EvidenceRecord(evidence_id=c.key,comment=c,collected_at=bundle.collected_at) for c in additions]
        for r in records:
            self._evidence[r.evidence_id]=r
            self._by_account.setdefault(r.comment.account_key,{})[r.evidence_id]=r
            self._by_discussion.setdefault(r.comment.discussion_key,{})[r.evidence_id]=r
            counts=self._account_discussion_counts.setdefault(r.comment.account_key,{})
            counts[r.comment.discussion_key]=counts.get(r.comment.discussion_key,0)+1
        if self.index is not None:self.index.index(bundle.discussion,records)
        return bundle
    @property
    def count(self):return len(self._evidence)
    def has_account(self,key):return bool(self._by_account.get(key))
    def counts(self,key,original):
        counts=self._account_discussion_counts.get(key,{})
        return len(self._by_account.get(key,{}))-counts.get(original,0),len(counts)-int(original in counts)
    def evidence(self, evidence_id):
        if evidence_id not in self._evidence:
            raise EvidenceError('Unknown evidence reference')
        return self._evidence[evidence_id]
    def records(self, accounts=None, discussion=None):
        if accounts is not None:
            rows=(r for key in sorted(accounts) for r in self._by_account.get(key,{}).values())
        elif discussion is not None:rows=self._by_discussion.get(discussion,{}).values()
        else:rows=self._evidence.values()
        return tuple(r for r in rows if discussion is None or r.comment.discussion_key==discussion)
    def bundles(self):
        return tuple(self._bundles.values())
    def get(self, identifier):
        return self._bundles.get('youtube:'+identifier)
