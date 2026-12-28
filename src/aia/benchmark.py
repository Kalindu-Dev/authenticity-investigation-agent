"""Reproducible report metrics; ground truth only for the bundled fictional fixture."""
import argparse
import asyncio
import json
from pathlib import Path
from aia.agents.engine import Baseline
from aia.config import Settings
from aia.orchestrator import Investigation
from aia.platforms.demo import Demo
from aia.resources import Resources


def metrics(report):
    outcomes=report['outcomes']; usage=report['usage']
    history=report.get('shared_discovery')
    if history is None:
        history=[h for o in outcomes for h in o['discovery'] if isinstance(h,dict)]
    original=report.get('original') or {}
    keys={o['key'] for o in outcomes}
    additional={e['evidence_id'] for e in report['evidence'] if e['comment']['discussion_id']!=original.get('native_id') and e['comment'].get('author') and 'youtube:'+e['comment']['author']['native_id'] in keys}
    return {'attempted':len(outcomes),'sufficient':sum(o['status']=='sufficient' for o in outcomes),
            'completed_individual':sum(o.get('analysis_status')=='complete' for o in outcomes),
            'collective_completed':report.get('collective') is not None,
            'additional_evidence_count':len(additional),'logical_searches':sum('query' in h for h in history),
            'logical_video_inspections':sum('video' in h for h in history),
            'unique_video_inspections':len({h['video'] for h in history if 'video' in h}),
            'complete_samples':sum(b['complete'] for b in report['coverage']),
            'sampled_comments':sum(b['sampled'] for b in report['coverage']),
            **{k:usage.get(k,0) for k in ('search_requests','collection_requests','model_requests','input_tokens','output_tokens','tool_calls','elapsed_seconds')}}


def fixture_benchmark():
    source=Demo(); s=Settings(video_url='demo')
    e=Investigation(s,source,Baseline(),Resources(s)); report=asyncio.run(e.execute(source.original))
    targets={o['key'] for o in report['outcomes']}
    expected={c.key for b in source.bundles.values() if b.discussion.native_id!=source.original for c in b.comments if c.account_key in targets}
    observed={r['evidence_id'] for r in report['evidence'] if r['comment']['discussion_id']!=source.original}
    result=metrics(report)
    result['fixture_expected_matches']=len(expected)
    result['fixture_recovered_matches']=len(expected&observed)
    result['fixture_recall']=len(expected&observed)/len(expected) if expected else None
    result['fixture_precision']=len(expected&observed)/len(observed) if observed else None
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,help='Summarize an existing v2/v3 JSON report without new API calls')
    args=parser.parse_args()
    data=metrics(json.loads(args.report.read_text(encoding='utf-8'))) if args.report else fixture_benchmark()
    print(json.dumps(data,indent=2))

if __name__=='__main__': main()
