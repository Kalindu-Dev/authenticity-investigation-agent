"""Local SQLite activity/checkpoints and an independent cancellable worker."""
from __future__ import annotations
import asyncio
import json
import os
import sqlite3
import threading
import uuid
from pathlib import Path
from contextlib import contextmanager
import httpx
from dotenv import load_dotenv
from aia.agents.engine import Baseline
from aia.errors import ConfigurationError, CollectionError, BudgetExceeded
from aia.orchestrator import Investigation
from aia.platforms.demo import Demo
from aia.platforms.http import JsonClient
from aia.platforms.youtube import YouTube
from aia.platforms.urls import video_id
from aia.resources import Resources
from aia.quota import DailyQuota


def environment():
    load_dotenv()
    return {k:os.getenv(k,'').strip() for k in ('OPENAI_API_KEY','YOUTUBE_API_KEY','AIA_MODEL')}


class Journal:
    def __init__(self,path):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, body TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, body TEXT NOT NULL)')
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()
    def set(self,key,value):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO state VALUES (?,?)',(key,json.dumps(value,ensure_ascii=False)))
    def get(self,key,default=None):
        with self.connect() as db:
            row=db.execute('SELECT body FROM state WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else default
    def event(self,value):
        with self.connect() as db:
            db.execute('INSERT INTO events(body) VALUES (?)',(json.dumps(value,ensure_ascii=False),))
    def events(self,limit=100):
        with self.connect() as db:
            rows=db.execute('SELECT seq,body FROM events ORDER BY seq DESC LIMIT ?',(limit,)).fetchall()
        return [{'seq':seq,**json.loads(body)} for seq,body in reversed(rows)]


async def preview(settings,demo=False,root='outputs'):
    resources=Resources(settings)
    if demo:
        source=Demo()
        return await source.sample(source.original,settings.initial_comments,settings.initial_reply_requests),resources.snapshot()
    env=environment()
    if not env['YOUTUBE_API_KEY']:
        raise ConfigurationError('Set YOUTUBE_API_KEY in .env')
    resources.daily_quota=DailyQuota(Path(root)/'.aia_quota_pacific.sqlite3',settings.daily_search_limit,settings.daily_collection_limit)
    async with httpx.AsyncClient(timeout=20,trust_env=False) as http:
        source=YouTube(JsonClient(http,resources,env['YOUTUBE_API_KEY']))
        async with asyncio.timeout(settings.timeout_seconds):
            identifier=video_id(settings.video_url)
            discussion=await source.discussion(identifier)
            try:bundle=await source.sample(identifier,settings.initial_comments,settings.initial_reply_requests)
            except (CollectionError,BudgetExceeded) as exc:
                from aia.models import DiscussionBundle
                bundle=DiscussionBundle(discussion=discussion,comments=(),complete=False,limitations=(str(exc),))
    return bundle,resources.snapshot()


async def execute(settings,journal,resources,demo=False,preview_bundle=None,approve_plan=None):
    backend=None
    try:
        if demo:
            source=Demo()
            backend=Baseline()
            engine=Investigation(settings,source,backend,resources,journal.event,lambda r:journal.set('report',r),approve_plan=approve_plan)
            return await engine.execute(source.original,preview_bundle)
        env=environment()
        if not settings.instructions.strip(): raise ConfigurationError('What do you want to find? is required')
        if not all(env.values()):
            raise ConfigurationError('Set OPENAI_API_KEY, YOUTUBE_API_KEY and AIA_MODEL in .env')
        from aia.agents.openai_backend import OpenAIBackend
        backend=OpenAIBackend(env['AIA_MODEL'],env['OPENAI_API_KEY'],settings)
        async with httpx.AsyncClient(timeout=20,trust_env=False) as http:
            source=YouTube(JsonClient(http,resources,env['YOUTUBE_API_KEY']))
            engine=Investigation(settings,source,backend,resources,journal.event,lambda r:journal.set('report',r),approve_plan=approve_plan)
            return await engine.execute(video_id(settings.video_url),preview_bundle)
    finally:
        if backend and hasattr(backend,'close'):
            await backend.close()


class Worker:
    def __init__(self,settings,demo=False,preview_bundle=None,preview_usage=None,root='outputs',review_strategy=False):
        if not demo and not settings.instructions.strip(): raise ConfigurationError('What do you want to find? is required')
        self.id=uuid.uuid4().hex
        self.journal=Journal(Path(root)/self.id/'investigation.sqlite3')
        self.resources=Resources(settings)
        if not demo: self.resources.daily_quota=DailyQuota(Path(root)/'.aia_quota_pacific.sqlite3',settings.daily_search_limit,settings.daily_collection_limit)
        self.loop=None
        self.task=None
        self.thread=None
        self.review_strategy=review_strategy
        self.approval_lock=threading.Lock(); self.approval_value=None; self.approval_contract=None
        if preview_usage:
            if preview_usage['collection_requests']>settings.collection_limit or preview_usage['search_requests']>settings.search_limit:
                raise ConfigurationError('Approved investigation budget is below already-used preview requests')
            self.resources.collection_requests=preview_usage['collection_requests']
            self.resources.search_requests=preview_usage['search_requests']
            self.resources.by_endpoint=dict(preview_usage.get('by_endpoint',{}))
            self.resources.cache_hits=dict(preview_usage.get('cache_hits',{}))
        self.settings,self.demo,self.preview=settings,demo,preview_bundle
        self.journal.set('status','created')
        if preview_usage: self.journal.set('preview_usage',preview_usage)
        self.journal.set('settings',settings.model_dump(mode='json'))
    async def await_approval(self,plan,contract):
        with self.approval_lock:
            self.approval_contract=contract
            self.approval_value=None
        self.journal.set('approval',{'plan':plan.model_dump(mode='json'),'contract':contract.model_dump(mode='json')})
        self.journal.set('status','awaiting_approval')
        try:
            while not self.resources.cancelled.is_set():
                with self.approval_lock:
                    value=self.approval_value
                if value is not None:
                    self.journal.set('approval_accepted',value.model_dump(mode='json'))
                    self.journal.set('status','running')
                    return value
                await asyncio.sleep(.2)
            raise asyncio.CancelledError()
        finally:
            with self.approval_lock:self.approval_contract=None

    def approve(self,values):
        from aia.completion import CompletionContract
        with self.approval_lock:
            if self.approval_contract is None or self.approval_value is not None:
                raise ConfigurationError('There is no pending strategy approval')
            original=self.approval_contract
            allowed={'discussion_target','search_topics','search_pages_per_topic','minimum_additional_comments','minimum_additional_videos'}
            if not set(values)<=allowed:raise ConfigurationError('Only completion objectives may be edited at approval')
            proposed=CompletionContract.model_validate({**original.model_dump(),**values})
            if bool(proposed.search_topics)!=bool(original.search_topics) or bool(proposed.search_pages_per_topic)!=bool(original.search_pages_per_topic):
                raise ConfigurationError('Cannot enable or disable discovery methods at approval')
            self.approval_value=proposed

    def start(self):
        if self.thread is not None:
            raise RuntimeError('Worker already started')
        self.thread=threading.Thread(target=self._main,name='aia-'+self.id[:8],daemon=True)
        self.thread.start()
    def cancel(self):
        if self.resources.cancelled.is_set():
            return
        self.resources.cancelled.set()
        if self.loop and self.task and not self.task.done():
            try:
                self.loop.call_soon_threadsafe(self.task.cancel)
            except RuntimeError:
                pass
    def _main(self):
        self.journal.set('status','running')
        async def run():
            self.loop=asyncio.get_running_loop()
            self.task=asyncio.current_task()
            if self.resources.cancelled.is_set():
                self.journal.set('status','cancelled')
                return
            result=await execute(self.settings,self.journal,self.resources,self.demo,self.preview,self.await_approval if self.review_strategy else None)
            self.journal.set('report',result)
            self.journal.set('status','cancelled' if self.resources.cancelled.is_set() else 'finished')
        try:
            asyncio.run(run())
        except asyncio.CancelledError:
            self.journal.set('status','cancelled')
        except Exception as exc:
            self.journal.set('error',str(exc) if isinstance(exc,ConfigurationError) else f'Worker failed ({type(exc).__name__})')
            self.journal.set('status','failed')
        finally:
            self.loop=None
            self.task=None
