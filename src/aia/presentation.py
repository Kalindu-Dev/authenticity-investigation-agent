"""Shared presentation rules; a numerical floor is not an authenticity verdict."""


def assessment_label(item, report):
    if not item.get('evidence_floor_met', item.get('status')=='sufficient'):
        return 'Insufficient evidence','#657181'
    a=item.get('assessment')
    if report.get('source')=='synthetic' or not a or item.get('analysis_status')!='complete':
        return 'Inconclusive','#527BA8'
    level=a.get('review_level')
    if level=='insufficient evidence':return 'Insufficient evidence','#657181'
    if level in {'strong grounds for review','moderate grounds for review'} and a.get('findings'):
        return 'Suspicious activity detected','#A64B4B'
    if level=='no concerning evidence observed':return 'No suspicious activity detected','#267447'
    return 'Inconclusive','#527BA8'


STAGES=('Strategy','Approval','Discovery','Analysis','Report')
# Inline SVG icons; no external assets or scripts.
ICONS=(
    '<path d="M12 4a4 4 0 0 0-7 3 4 4 0 0 0-1 7 4 4 0 0 0 5 5l3-2m0-13a4 4 0 0 1 7 3 4 4 0 0 1 1 7 4 4 0 0 1-5 5l-3-2m0-13v13M7 8l2 2m8-2-2 2"/>',
    '<rect x="5" y="5" width="14" height="14" rx="3"/><path d="m9 12 2 2 4-5"/>',
    '<ellipse cx="12" cy="6" rx="6" ry="3"/><path d="M6 6v12c0 4 12 4 12 0V6M6 12c0 4 12 4 12 0"/>',
    '<path d="M8 4H5v4m11-4h3v4M5 16v4h3m11-4v4h-3M8 10h8m-8 4h8"/>',
    '<rect x="6" y="4" width="12" height="16" rx="2"/><path d="M9 9h6m-6 4h6m-6 4h4"/>')


def activity_state(status,phase,finalizing=False,progress=None):
    if status=='finished':return 'Completed','done',5,-1
    if status=='awaiting_approval':return 'Awaiting approval','wait',1,-1
    if status in {'failed','cancelled'}:
        done={'initial':0,'planning':0,'discovery':2,'analysis':3,'finished':4}.get(phase,0)
        if progress and progress.get('mode') and phase=='finished' and not progress.get('coverage_boundary_reached'):done=2
        return ('Failed','error',done,-1) if status=='failed' else ('Cancelled','stop',done,-1)
    if finalizing or phase=='finished':return 'Finalizing report','run',4,4
    if status in {'created','running'}:
        return {'planning':('Planning','run',0,0),'discovery':('Discovery','collect',2,2),'analysis':('Analysis','run',3,3)}.get(phase,('Initializing','run',0,0))
    return '','idle',0,-1


def activity_html(label,kind,completed,active):
    blue='#527BA8'; grey='#94A3B8'; green='#16A34A'; neutral='#e9edf1'; color='#DC2626' if kind=='error' else blue if kind in {'run','collect'} else grey
    circle=f'<circle cx="50" cy="50" r="38" fill="none" stroke="{color}" stroke-width="3" opacity=".14"/>'
    if kind in {'run','collect'}:circle+=f'<circle class="motion" cx="50" cy="50" r="38" fill="none" stroke="{color}" stroke-width="3" stroke-linecap="round" stroke-dasharray="76 163"/>'
    elif kind=='wait':circle+=f'<circle class="motion" cx="50" cy="50" r="38" stroke="{color}" stroke-width="3" fill="none"/><path d="M45 42V58 M55 42V58" stroke="{color}" stroke-width="3" stroke-linecap="round"/>'
    else:
        symbol={'done':f'<path d="M40 50l7 7 14-15" fill="none" stroke="{color}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>','error':f'<path d="M50 37v16 M50 61v1" stroke="{color}" stroke-width="3.5" stroke-linecap="round"/>','stop':f'<rect x="44" y="44" width="12" height="12" rx="2" fill="{color}"/>'}.get(kind,f'<circle cx="50" cy="50" r="4" fill="{color}"/>')
        circle+=f'<circle cx="50" cy="50" r="38" stroke="{color}" stroke-width="3" fill="none" opacity=".65"/>'+symbol
    stages=[]
    for i,name in enumerate(STAGES):
        bg=green if i<completed else blue if i==active else neutral
        ink='#fff' if i<completed or i==active else '#657181'
        icon='<path d="m6 12 4 4 8-9"/>' if i<completed else ICONS[i]
        left=green if 0<i<=completed else neutral
        right=green if i<min(completed,4) else neutral
        stages.append(f'<div class="aia-stage"><div class="aia-track"><i style="background:{left}"></i><span style="background:{bg};color:{ink}"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">{icon}</svg></span><i style="background:{right}"></i></div><div>{name}</div></div>')
    return '''<style>
.aia-activity{padding:12px 0 16px;text-align:center}.aia-ring{width:100px;height:100px;display:block;margin:0 auto}.aia-ring .motion{transform-origin:50px 50px}.aia-ring.run .motion{animation:aiaSpin 1.8s linear infinite}.aia-ring.collect .motion{animation:aiaSpin 1.2s linear infinite}.aia-ring.wait .motion{animation:aiaPulse 2.4s ease-in-out infinite}@keyframes aiaSpin{to{transform:rotate(360deg)}}@keyframes aiaPulse{0%,100%{opacity:.25;transform:scale(.94)}50%{opacity:1;transform:scale(1)}}@media(prefers-reduced-motion:reduce){.aia-ring .motion{animation:none!important}}.aia-status{height:34px;margin:6px 0 18px;font-size:18px;font-weight:600}.aia-stages{display:flex;border-block:1px solid #e5e7eb;padding:22px 0 20px}.aia-stage{flex:1;min-width:0;text-align:center;font-size:14px;color:#657181}.aia-track{display:flex;align-items:center;margin-bottom:6px}.aia-track i{height:2px;flex:1}.aia-track span{width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center}.aia-track svg{display:block}
</style>'''+f'<div class="aia-activity" role="status" aria-label="{label or "Idle"}"><svg class="aia-ring {kind}" viewBox="0 0 100 100" aria-hidden="true">{circle}</svg><div class="aia-status" style="color:{color}">{label}</div><div class="aia-stages">{"".join(stages)}</div></div>'
