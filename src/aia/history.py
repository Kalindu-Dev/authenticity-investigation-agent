"""Read recent completed local journals and optionally imported JSON reports.

Only operational summaries enter calibration. No extra database or model needed.
"""
from pathlib import Path
from contextlib import closing
import json
import sqlite3
from aia.calibration import Observation

MAX_REPORT_BYTES=32*1024*1024


def observation_from_json(data):
    if len(data)>MAX_REPORT_BYTES:
        raise ValueError('Calibration report is too large (32 MiB limit)')
    try:
        report=json.loads(data)
        if not isinstance(report,dict): raise ValueError('Expected an investigation report object')
        observation=Observation.from_report(report)
        if observation is None:
            raise ValueError('Report is not a usable completed live scanner investigation (schema 4 or later, at least three scanned videos)')
        return observation
    except (UnicodeDecodeError,json.JSONDecodeError,RecursionError) as exc:
        raise ValueError('Invalid calibration JSON report') from exc


def recent_observations(root='outputs',limit=20):
    result=[]
    paths=[]
    for p in Path(root).glob('*/investigation.sqlite3'):
        try: paths.append((p.stat().st_mtime,p))
        except OSError: continue
    for _,path in sorted(paths,reverse=True)[:limit]:
        try:
            # Read-only: opening history must not create or modify old journals.
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
                status=db.execute("SELECT body FROM state WHERE key='status'").fetchone()
                if not status or json.loads(status[0])!='finished': continue
                length=db.execute("SELECT length(CAST(body AS BLOB)) FROM state WHERE key='report'").fetchone()
                if not length or length[0]>MAX_REPORT_BYTES: continue
                row=db.execute("SELECT body FROM state WHERE key='report'").fetchone()
            if row:
                observation=observation_from_json(row[0].encode())
                if observation not in result: result.append(observation)
        except (sqlite3.Error,OSError,ValueError,TypeError):
            continue
    return result
