"""Fixed endpoint client, separate request counters, sanitized retries."""
import asyncio
import httpx
from aia.errors import CollectionError
from aia.resources import Resources


class JsonClient:
    ENDPOINTS = {'search','videos','commentThreads','comments'}

    def __init__(self, client: httpx.AsyncClient, budget: Resources, key: str):
        self.client, self.budget, self.key = client, budget, key

    async def get(self, endpoint, params):
        if endpoint not in self.ENDPOINTS:
            raise CollectionError('Invalid API endpoint')
        for attempt in range(self.budget.settings.retries + 1):
            self.budget.reserve_api(endpoint == 'search')
            try:
                response = await self.client.get('https://www.googleapis.com/youtube/v3/'+endpoint,
                    params={**params,'key':self.key}, follow_redirects=False)
            except httpx.RequestError:
                if attempt < self.budget.settings.retries:
                    await asyncio.sleep(0.5)
                    continue
                raise CollectionError('YouTube network request failed') from None
            if response.status_code in {429,500,502,503,504} and attempt < self.budget.settings.retries:
                try:
                    delay = max(0,float(response.headers.get('Retry-After','1')))
                except ValueError:
                    delay = 1
                if delay <= 5:
                    await asyncio.sleep(delay)
                    continue
            if not response.is_success:
                raise CollectionError(f'YouTube returned HTTP {response.status_code}')
            try:
                result = response.json()
                if not isinstance(result,dict):
                    raise ValueError
                return result
            except ValueError:
                raise CollectionError('YouTube returned invalid JSON') from None
        raise CollectionError('YouTube request failed')
