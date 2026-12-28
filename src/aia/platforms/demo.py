"""Explicitly synthetic fixture source; never pretends to call a provider."""
from importlib.resources import files
from aia.models import Dataset
from aia.errors import CollectionError

class Demo:
    synthetic = True
    original = 'demo-original'
    def __init__(self):
        dataset = Dataset.model_validate_json(files('aia').joinpath('fixtures/youtube.json').read_text())
        self.bundles = {b.discussion.native_id:b for b in dataset.discussions}
        self.cache = {}
    async def search(self, query, limit):
        words = set(query.lower().split())
        items = [b.discussion for b in self.bundles.values() if b.discussion.native_id != self.original]
        items.sort(key=lambda d:-len(words & set((d.title+' '+d.description).lower().split())))
        return [{'id':d.native_id,'title':d.title,'description':d.description} for d in items[:limit]]
    async def sample(self, identifier, limit, reply_requests):
        if identifier not in self.bundles:
            raise CollectionError('Fixture discussion unavailable')
        b = self.bundles[identifier]
        return b.model_copy(update={'comments':b.comments[:limit],'complete':b.complete and len(b.comments)<=limit,
            'limitations':(*b.limitations,'Sample capped') if len(b.comments)>limit else b.limitations})
