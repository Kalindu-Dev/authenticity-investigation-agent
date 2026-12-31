"""Fixed endpoint client, separate request counters, sanitized retries."""
import asyncio
import re
import httpx
from aia.errors import CollectionError, BudgetExceeded
from aia.resources import Resources


class JsonClient:
    ENDPOINTS = {'search','videos','commentThreads','comments','channels','playlistItems'}

    def __init__(self, client: httpx.AsyncClient, budget: Resources, key: str, cache=None):
        self.client, self.budget, self.key = client, budget, key
        self.cache=cache

    async def get(self, endpoint, params):
        if endpoint not in self.ENDPOINTS:
            raise CollectionError('Invalid API endpoint')
        self.budget.check_discovery() if self.budget.phase=='discovery' else self.budget.check()
        if self.cache is not None:
            cached=self.cache.get(endpoint,params)
            if cached is not None:
                key='http:'+endpoint
                self.budget.cache_hits[key]=self.budget.cache_hits.get(key,0)+1
                return cached
        for attempt in range(self.budget.settings.retries + 1):
            self.budget.reserve_api(endpoint == 'search', endpoint)
            try:
                response = await self.client.get('https://www.googleapis.com/youtube/v3/'+endpoint,
                    params={**params,'key':self.key}, follow_redirects=False)
            except httpx.RequestError:
                if attempt < self.budget.settings.retries:
                    await asyncio.sleep(0.5)
                    continue
                raise CollectionError(f'YouTube {endpoint}: network request failed (attempt {attempt+1})') from None
            if response.status_code in {429,500,502,503,504} and attempt < self.budget.settings.retries:
                try:
                    delay = max(0,float(response.headers.get('Retry-After','1')))
                except ValueError:
                    delay = 1
                if delay <= 5:
                    await asyncio.sleep(delay)
                    continue
            if not response.is_success:
                reason = "unknown"
                try:
                    errors = response.json().get('error', {}).get('errors', [])
                    candidate = errors[0].get('reason', '') if errors else ''
                    # Never log provider messages, URLs, request parameters or secrets.
                    if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,79}', candidate) and self.key not in candidate:
                        reason = candidate
                except (ValueError, TypeError, AttributeError, IndexError):
                    pass
                if reason in {'quotaExceeded','dailyLimitExceeded','dailyLimitExceededUnreg','rateLimitExceeded'}:
                    if reason!='rateLimitExceeded':
                        if endpoint=='search': self.budget.provider_search_blocked=True
                        else: self.budget.provider_collection_blocked=True
                    raise BudgetExceeded(f'YouTube {endpoint}: HTTP {response.status_code} ({reason}; attempt {attempt+1})')
                raise CollectionError(f'YouTube {endpoint}: HTTP {response.status_code} ({reason}; attempt {attempt+1})')
            try:
                result = response.json()
                if not isinstance(result,dict) or 'error' in result:
                    raise ValueError
                if self.cache is not None:self.cache.put(endpoint,params,result)
                return result
            except ValueError:
                raise CollectionError('YouTube returned invalid JSON') from None
        raise CollectionError('YouTube request failed')
