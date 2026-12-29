"""Offline smoke test and local application launcher."""
import argparse
import asyncio
from pathlib import Path
from aia.agents.engine import Baseline
from aia.config import Settings
from aia.orchestrator import Investigation
from aia.platforms.demo import Demo
from aia.reporting.writer import html_report,json_report
from aia.resources import Resources


def main():
    parser=argparse.ArgumentParser(description='AIA local offline smoke test')
    parser.add_argument('command',choices=['demo'])
    parser.add_argument('--output',default='outputs/demo')
    args=parser.parse_args()
    s=Settings(video_url='demo',automatic_target=5,maximum_candidates=10)
    e=Investigation(s,Demo(),Baseline(),Resources(s))
    report=asyncio.run(e.execute('demo-original'))
    path=Path(args.output);path.mkdir(parents=True,exist_ok=True)
    (path/'report.json').write_text(json_report(report),encoding='utf-8')
    (path/'report.html').write_text(html_report(report),encoding='utf-8')
    print(report['stop_reason'],f'({report["automatic_sufficient"]} sufficient)')
    return 1 if report['errors'] else 0
