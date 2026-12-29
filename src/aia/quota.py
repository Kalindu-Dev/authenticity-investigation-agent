"""Persistent application-wide daily YouTube safeguards (Pacific time, not provider quota)."""
from contextlib import closing, contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import sqlite3
from aia.errors import BudgetExceeded

# Code-level local ceilings, deliberately separate from per-investigation values.
DAILY_SEARCH_LIMIT=100
DAILY_COLLECTION_LIMIT=10000


class DailyQuota:
    def __init__(self, path, search_limit=DAILY_SEARCH_LIMIT, collection_limit=DAILY_COLLECTION_LIMIT):
        self.path=Path(path)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        self.limits={'search':search_limit,'collection':collection_limit}
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS daily_usage (day TEXT, category TEXT, used INTEGER NOT NULL, PRIMARY KEY(day,category))')

    @contextmanager
    def connect(self):
        # Connection context commits/rolls back; closing releases the descriptor.
        with closing(sqlite3.connect(self.path,timeout=10)) as db:
            with db:
                yield db

    @staticmethod
    def day():
        return datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()

    def reserve(self, search):
        category='search' if search else 'collection'
        day=self.day()
        try:
            with self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                row=db.execute('SELECT used FROM daily_usage WHERE day=? AND category=?',(day,category)).fetchone()
                used=row[0] if row else 0
                if used>=self.limits[category]:
                    raise BudgetExceeded(f'Application daily YouTube {category} safeguard reached (Pacific time)')
                db.execute('INSERT INTO daily_usage VALUES (?,?,?) ON CONFLICT(day,category) DO UPDATE SET used=excluded.used',(day,category,used+1))
        except sqlite3.Error:
            raise BudgetExceeded('Local daily quota accounting unavailable; API request not sent') from None

    def snapshot(self):
        day=self.day()
        with self.connect() as db:
            rows=dict(db.execute('SELECT category,used FROM daily_usage WHERE day=?',(day,)))
        return {'pacific_date':day,'used':{k:rows.get(k,0) for k in self.limits},'limits':dict(self.limits)}
