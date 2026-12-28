"""Export JSON and self-contained escaped HTML, without external scripts."""
import json
from jinja2 import Environment, BaseLoader, select_autoescape

TEMPLATE = '''<!doctype html><html lang="en"><meta charset="utf-8"><title>AIA report</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:1000px;margin:40px auto;padding:0 24px;color:#253044}h1,h2{color:#172132}article{border:1px solid #ccd3da;padding:15px;margin:12px 0;border-radius:8px}small{color:#536171}pre{white-space:pre-wrap;overflow-wrap:anywhere}blockquote{border-left:3px solid #95a3b6;padding-left:12px}a{color:#12579e}</style>
<h1>Investigation report</h1><p>{{r.source}} · {{r.backend}} · {{r.stop_reason}}</p>
{% if r.original %}<h2>{{r.original.title}}</h2>{% endif %}
<p>Automatic candidates: {{r.automatic_sufficient}} sufficient / {{r.automatic_attempted}} attempted; {{r.replacements}} replacements.</p>
{% if r.limiting_resources is defined and r.limiting_resources %}<p>Reached limits: {{r.limiting_resources|join(', ')}}</p>{% endif %}
{% if r.settings.configuration_trace is defined and r.settings.configuration_trace %}<h2>Budget planning</h2><p>{{r.settings.configuration_trace.profile}} profile · {{r.settings.configuration_trace.comparable_reports}} comparable reports · {{r.settings.configuration_trace.planned_followup_videos}} planned follow-up videos. Estimates are not coverage guarantees.</p><details><summary>Resolved settings and calculation trace</summary><pre>{{r.settings|tojson(indent=2)}}</pre>{% if r.application_hard_limits is defined %}<pre>{{r.application_hard_limits|tojson(indent=2)}}</pre>{% endif %}</details>{% endif %}
<h2>Limitations</h2>{% for item in r.limitations+r.errors %}<p>{{item}}</p>{% endfor %}
<h2>Individual observations</h2>{% for item in r.outcomes %}<article><b>{{item.account.display_name}}</b> — {{item.origin}} / {{item.status}}
<p>{{item.additional_comments}} additional comments in {{item.additional_videos}} videos.</p>{% for error in item.errors %}<p>{{error}}</p>{% endfor %}
{% if item.assessment %}<p>{{item.assessment.summary}}</p>{% for f in item.assessment.findings %}<h3>{{f.signal}}</h3><p>{{f.observation}}</p><p>{{f.interpretation}}</p>{% for c in f.citations %}<blockquote>{{c.quote}} <small>{{c.evidence_id}}</small></blockquote>{% endfor %}{% for l in f.limitations %}<p><small>{{l}}</small></p>{% endfor %}{% endfor %}{% endif %}
{% if r.shared_discovery is defined %}<p><small>Shared discovery step indices (zero-based): {{item.discovery|join(', ')}}.</small></p>{% if item.final_additional_comments != item.additional_comments %}<p>Final evidence after later shared collection: {{item.final_additional_comments}} comments / {{item.final_additional_videos}} videos.</p>{% endif %}{% else %}<details><summary>Discovery attempts</summary><pre>{{item.discovery|tojson(indent=2)}}</pre></details>{% endif %}</article>{% endfor %}
<h2>Collective observations</h2>{% if r.collective %}{% if r.collective_status is defined %}<p><small>{{r.collective_status}}</small></p>{% endif %}<p>{{r.collective.summary}}</p>{% for f in r.collective.findings %}<article><b>{{f.signal}}</b><p>{{f.observation}}</p><p>{{f.interpretation}}</p>{% for c in f.citations %}<blockquote>{{c.quote}} <small>{{c.evidence_id}}</small></blockquote>{% endfor %}{% for l in f.limitations %}<p><small>{{l}}</small></p>{% endfor %}</article>{% endfor %}{% else %}<p>No completed collective assessment.</p>{% endif %}
{% if r.shared_discovery is defined %}<h2>Shared discovery history</h2><pre>{{r.shared_discovery|tojson(indent=2)}}</pre>{% endif %}<h2>Coverage and resource use</h2>{% if r.schema_version >= 4 %}<p>Examined counts describe unique returned comments. Retained counts include matching eligible accounts and limited reply context; they need not equal exported evidence counts. Top-level exhaustion does not imply complete reply coverage. Provider comment totals are not a top-level-thread denominator.</p>{% if r.discovery_summary is defined %}<pre>{{r.discovery_summary|tojson(indent=2)}}</pre>{% endif %}{% endif %}<pre>{{r.coverage|tojson(indent=2)}}</pre><pre>{{r.usage|tojson(indent=2)}}</pre>
<h2>Evidence</h2>{% for e in r.evidence %}<article><small>{{e.evidence_id}} · {{e.comment.published_at}}</small><p>{{e.comment.text}}</p><a href="{{e.comment.source_url}}" rel="noreferrer">Original comment</a></article>{% endfor %}</html>'''


def json_report(report):
    return json.dumps(report,ensure_ascii=False,indent=2)


def html_report(report):
    env=Environment(loader=BaseLoader(),autoescape=select_autoescape(default_for_string=True,default=True))
    return env.from_string(TEMPLATE).render(r=report)
