"""Investigation-local SQLite response cache and normalized evidence index.

Raw responses are temporary; credentials never form part of the cache key.
The worker removes this database on completion/cancellation. A later run
cleans abandoned caches older than their maximum allowed retention.
"""
from contextlib import contextmanager
from pathlib import Path
import hashlib
import json
import sqlite3
import time


class InvestigationCache:
    def __init__(self, path, retention_hours=24):
        self.path=Path(path)
        self.ttl=retention_hours*3600
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS api_response_cache(
              key TEXT PRIMARY KEY, endpoint TEXT NOT NULL,
              response TEXT NOT NULL, expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS evidence_index(
              evidence_id TEXT PRIMARY KEY, account_key TEXT, video_key TEXT NOT NULL,
              body TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS evidence_by_account ON evidence_index(account_key,video_key);
            CREATE INDEX IF NOT EXISTS evidence_by_video ON evidence_index(video_key);
            CREATE TABLE IF NOT EXISTS video_index(video_key TEXT PRIMARY KEY,body TEXT NOT NULL);
            ''')
            db.execute('DELETE FROM api_response_cache WHERE expires<=?',(time.time(),))

    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        try:
            with db:yield db
        finally:db.close()

    @staticmethod
    def key(endpoint,params):
        # Include every response-affecting parameter, including pageToken;
        # this client supplies authentication independently of request params.
        encoded=json.dumps([endpoint,params],sort_keys=True,ensure_ascii=False,separators=(',',':'))
        return hashlib.sha256(encoded.encode()).hexdigest()

    def get(self,endpoint,params):
        key=self.key(endpoint,params)
        with self.connect() as db:
            row=db.execute('SELECT response FROM api_response_cache WHERE key=? AND expires>?',(key,time.time())).fetchone()
        return json.loads(row[0]) if row else None

    def put(self,endpoint,params,response):
        if not isinstance(response,dict) or 'error' in response:return
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO api_response_cache VALUES(?,?,?,?)',(self.key(endpoint,params),endpoint,json.dumps(response,ensure_ascii=False),time.time()+self.ttl))

    def index(self,discussion,records):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO video_index VALUES(?,?)',(discussion.key,discussion.model_dump_json()))
            db.executemany('INSERT OR IGNORE INTO evidence_index VALUES(?,?,?,?)',[(r.evidence_id,r.comment.account_key,r.comment.discussion_key,r.model_dump_json()) for r in records])

    def counts(self,account_key,original_key):
        with self.connect() as db:
            return tuple(db.execute('SELECT COUNT(*),COUNT(DISTINCT video_key) FROM evidence_index WHERE account_key=? AND video_key<>?',(account_key,original_key)).fetchone())

    def remove(self):
        # All connections are transaction-scoped, so no handles remain open.
        for suffix in ('','-wal','-shm','-journal'):
            Path(str(self.path)+suffix).unlink(missing_ok=True)


def cleanup_abandoned_caches(root):
    cutoff=time.time()-24*3600
    for path in Path(root).glob('*/response_cache.sqlite3'):
        try:
            if path.stat().st_mtime<cutoff:
                for suffix in ('','-wal','-shm','-journal'):Path(str(path)+suffix).unlink(missing_ok=True)
        except OSError:
            # A cache may be in use. Do not interfere with the active worker.
            pass
