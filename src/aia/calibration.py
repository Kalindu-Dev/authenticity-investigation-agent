"""Explainable, deterministic budget recommendations. No model or network calls.

Only operational aggregates are used; identity, comment content and review labels
never inform resource recommendations. A budget-limited run is not ground truth.
"""
from dataclasses import dataclass
from math import ceil, isfinite
from statistics import median
from aia.config import Settings, PROFILES
from aia.limits import HARD_LIMITS


def number(value, default=0):
    if isinstance(value, (int,float)) and not isinstance(value,bool) and isfinite(value) and value>=0:
        return value
    return default


def bounded(value, low, high):
    return min(high, max(low, value))


def round_up(value, step):
    return int(ceil(value/step)*step)


@dataclass(frozen=True)
class Observation:
    channel_id: str | None
    scope: str
    model: str | None
    scanned: int
    collection: int
    searches: int
    elapsed: float
    page_depth: int
    reply_depth: int
    median_size: float
    automatic_attempted: int
    automatic_sufficient: int
    analysis_requests: int
    analysis_input: int
    analysis_output: int
    budget_limited: bool
    analysis_seconds: float = 0.
    collection_seconds: float = 0.
    top_pages: int = 0
    top_page_matches: int = 0
    reply_pages: int = 0
    extra_reply_matches: int = 0
    split_yield_known: bool = False

    @classmethod
    def from_report(cls, r):
        try:
            if r.get('source')!='live YouTube API' or r.get('schema_version',0)<4:
                return None
            if not r.get('stop_reason') or any(x in r['stop_reason'].lower() for x in ('not started','cancel','failure','interrupted')):
                return None
            s,u,d=r['settings'],r['usage'],r['discovery_summary']
            scanned=int(number(d.get('scanned_videos')))
            collection=int(number(u.get('collection_requests')))
            if scanned<3 or collection<scanned or collection>HARD_LIMITS.collection_limit or scanned>HARD_LIMITS.max_videos:
                return None
            sizes=[number(c.get('reported_video_comment_count')) for c in r.get('coverage',[]) if 'examined' in c and number(c.get('reported_video_comment_count'))>0]
            agents=u.get('by_agent',{})
            analysis=[agents.get(role,{}) for role in ('individual','collective')]
            attempted=int(number(r.get('automatic_attempted')))
            sufficient=int(number(r.get('automatic_sufficient')))
            if sufficient>attempted or attempted>100: return None
            # Reject implausibly large/corrupt imported aggregates before arithmetic.
            if s['search_scope'] not in {'original channel','all channels'}: return None
            if number(u.get('elapsed_seconds'))>2*HARD_LIMITS.timeout_seconds: return None
            if not 1<=number(s.get('followup_pages'),20)<=200 or not 0<=number(s.get('followup_reply_requests'),5)<=100: return None
            if any(sum(number(a.get(k)) for a in analysis)>2*cap for k,cap in (
                    ('requests',HARD_LIMITS.model_requests),('input_tokens',HARD_LIMITS.input_tokens),('output_tokens',HARD_LIMITS.output_tokens))): return None
            if any(number(u.get('phase_seconds',{}).get(k))>2*HARD_LIMITS.timeout_seconds for k in ('initial','discovery','analysis')): return None
            if any(number(d.get(k))>collection for k in ('top_level_pages','reply_successful_pages')): return None
            return cls((r.get('original') or {}).get('channel_id'),s['search_scope'],r.get('model'),scanned,collection,
                       int(number(u.get('search_requests'))),number(u.get('elapsed_seconds')),
                       int(number(s.get('followup_pages'),20)),int(number(s.get('followup_reply_requests'),5)),median(sizes) if sizes else 0,
                       attempted,sufficient,*(int(sum(number(a.get(k)) for a in analysis)) for k in ('requests','input_tokens','output_tokens')),
                       collection>=number(s.get('collection_limit'),2000) or 'allowance' in r['stop_reason'].lower() or any(o.get('status')=='budget limited' for o in r.get('outcomes',[])),
                       number(u.get('phase_seconds',{}).get('analysis')),sum(number(u.get('phase_seconds',{}).get(k)) for k in ('initial','discovery')),
                       int(number(d.get('top_level_pages'))),int(number(d.get('top_level_matches'))+number(d.get('embedded_reply_matches'))),
                       int(number(d.get('reply_successful_pages'))),int(number(d.get('extra_reply_matches'))),
                       all(k in d for k in ('top_level_matches','embedded_reply_matches','extra_reply_matches','reply_successful_pages')))
        except (KeyError,TypeError,ValueError,AttributeError,OverflowError):
            return None


def comparable(history, scope, channel_id, page_depth, reply_depth):
    """Recent comparable reports; prefer same channel, similar scanner depths.

    Without a channel ID, use cold-start priors instead of assuming equivalence.
    """
    if not channel_id: return []
    return [x for x in history if x.channel_id==channel_id and x.scope==scope and
            .5<=x.page_depth/max(1,page_depth)<=2 and abs(x.reply_depth-reply_depth)<=max(3,reply_depth)][:5]


# GUI override metadata: label, min, max, concise help. Legacy internal names
# remain stable so saved settings/report schemas continue to work.
FIELDS={
 'initial_comments':('Initial comment sample',1,1000,'Comments retained from the original discussion for candidate selection and planning.'),
 'initial_reply_requests':('Initial extra reply requests',0,50,'Extra reply pages permitted while sampling the original discussion.'),
 'followup_pages':('Top-level pages per video',1,200,'Maximum scan depth in one follow-up video; each page returns up to 100 threads.'),
 'scan_batch_pages':('Pages per scan visit',1,50,'Pages read before giving another video a turn; does not change the per-video ceiling.'),
 'followup_reply_requests':('Extra reply requests per video',0,100,'Maximum additional reply pages beyond embedded replies in one video.'),
 'search_limit':('Search requests',0,100,'Total YouTube search API attempts; counted separately from collection.'),
 'collection_limit':('Collection requests',1,2000,'Total non-search YouTube API attempts: preview, metadata, comment pages, replies, retries.'),
 'searches_per_candidate':('Searches per shared pass',1,12,'Search operations before reassessing shared discovery; not per account.'),
 'candidate_collection_requests':('Collection requests per shared pass',1,500,'Collection allowance for one pass, inside the global collection budget.'),
 'videos_per_candidate':('Distinct videos per shared pass',1,50,'Distinct videos visited in one pass. Later passes can continue earlier scans.'),
 'discovery_rounds':('Discovery rounds per shared pass',1,10,'Maximum search/scan cycles before reviewing progress and candidate slots.'),
 'search_results':('Results per search',1,50,'Maximum videos returned by each search; not a promise to scan them all.'),
 'max_evidence':('Maximum retained evidence',500,30000,'Retained full evidence records, not comments examined by the scanner.'),
 'max_videos':('Maximum stored videos',1,200,'Distinct stored discussions including the original video.'),
 'timeout_seconds':('Time allowance (seconds)',10,14400,'Overall run deadline, including discovery and analysis.'),
 'model_requests':('Model requests',1,500,'Total OpenAI model request attempts; not YouTube requests or tool calls.'),
 'analysis_reserve':('Analysis model request reserve',0,450,'Requests protected from planning/discovery for individual and collective analysis.'),
 'input_tokens':('Input token allowance',5000,10000000,'Total estimated/admitted input usage across agents; actual billing is provider-side.'),
 'output_tokens':('Output token allowance',512,1000000,'Total output allowance across agents.'),
 'analysis_input_reserve':('Analysis input token reserve',0,5000000,'Input tokens protected from planning/discovery.'),
 'analysis_output_reserve':('Analysis output token reserve',0,500000,'Output tokens protected from planning/discovery.'),
 'analysis_time_reserve':('Analysis time reserve (seconds)',0,7200,'Time protected from discovery; analysis may use all remaining time.'),
 'max_output_tokens':('Output tokens per model call',256,64000,'Maximum response size, subject to model limits; not a target.'),
 'context_chars':('Context characters per model call',3000,1000000,'Prepared context size limit; characters are not tokens. Omitted evidence is reported.'),
 'model_timeout_seconds':('Model request timeout (seconds)',30,600,'Provider request timeout, inside the overall deadline.'),
 'retries':('YouTube API retries',0,2,'Additional attempts after retryable errors; each consumes allowance.'),
}


def recommend(base, profile='Balanced', manual_count=None, history=(), channel_id=None, model=None, overrides=None):
    """Return settings with trace. Objectives and explicit overrides are never rewritten.

    Use a plan of distinct videos, not multiplication of requests by account count.
    The prior is provisional and intentionally has generous model headroom.
    """
    if profile not in PROFILES: raise ValueError('Unknown investigation profile')
    overrides=dict(overrides or {})
    unknown=set(overrides)-set(FIELDS)-{'reply_budget_share','adaptive_reply_allocation'}
    if unknown: raise ValueError('Unknown resource override: '+', '.join(sorted(unknown)))
    for k,v in overrides.items():
        if k in FIELDS:
            _,lo,hi,_=FIELDS[k]
            if isinstance(v,bool) or not isinstance(v,int) or not lo<=v<=hi:
                raise ValueError(f'{k} override must be an integer between {lo} and {hi}')
        elif k=='reply_budget_share' and (not isinstance(v,(int,float)) or not .05<=v<=.8):
            raise ValueError('Reply share override must be between 5% and 80%')
        elif k=='adaptive_reply_allocation' and not isinstance(v,bool): raise ValueError('Adaptive reply allocation must be boolean')
    if manual_count is None: manual_count=len(set(base.selected_accounts))+len(set(base.selected_comments))
    if not isinstance(manual_count,int) or not 0<=manual_count<=100: raise ValueError('Invalid manual account count')
    defaults=Settings(video_url=base.video_url,**PROFILES[profile])
    objective_count=manual_count+base.automatic_target
    admitted=manual_count+(base.maximum_candidates if base.automatic_target else 0)
    profile_factor={'Quick':.55,'Balanced':1.,'Thorough':1.7}[profile]
    page_depth=overrides.get('followup_pages',defaults.followup_pages)
    reply_depth=overrides.get('followup_reply_requests',defaults.followup_reply_requests)
    observations=comparable(history,base.search_scope,channel_id,page_depth,reply_depth)
    # Fixed breadth baseline plus incremental objectives, not per-account multiplication.
    depth_factor=bounded((max(base.desired_additional_videos,base.min_additional_videos)/2)**.5,.75,2)
    breadth_factor=bounded((max(base.desired_additional_comments,base.min_additional_comments)/3)**.35,.8,1.8)
    uncapped_plan=ceil((25+1.5*objective_count)*profile_factor*depth_factor*breadth_factor)
    planned=bounded(uncapped_plan,1,HARD_LIMITS.max_videos-1)
    # Model profile priors are a floor, not a cap. Adjust cost estimate for deliberate depth changes.
    prior={'Quick':6.,'Balanced':10.5,'Thorough':18.}[profile]
    scale=bounded((page_depth/defaults.followup_pages)**.5,.5,3)
    if observations:
        rate=median(x.collection/x.scanned*bounded((page_depth/max(1,x.page_depth))**.5,.5,3)
                    +max(0,reply_depth-x.reply_depth)*.4 for x in observations)
        # Partial/capped historical runs cannot establish the full cost of coverage.
        rate=max(prior*.7,rate)
    else: rate=prior*scale+max(0,reply_depth-defaults.followup_reply_requests)*.4
    rate=bounded(rate,2,page_depth+reply_depth+4)
    recommended={k:getattr(defaults,k) for k in FIELDS}
    recommended.update(
        initial_comments=min(1000,max(defaults.initial_comments,round_up(admitted*5,20))),
        collection_limit=max(defaults.collection_limit,round_up(planned*rate*1.2+10,25)),
        search_limit=max(defaults.search_limit,ceil(planned/2)),
        max_videos=max(defaults.max_videos,planned+1),
        candidate_collection_requests=max(defaults.candidate_collection_requests,round_up(planned*rate/4,25)),
        videos_per_candidate=max(defaults.videos_per_candidate,ceil(planned/4)),
        model_requests=max(defaults.model_requests,admitted*3+30),
        analysis_reserve=max(defaults.analysis_reserve,admitted*2+4),
        input_tokens=max(defaults.input_tokens,admitted*60_000+500_000),
        output_tokens=max(defaults.output_tokens,admitted*12_000+60_000),
        max_evidence=max(defaults.max_evidence,admitted*100),
    )
    # Historical analysis cost is used only when the model matches, with floors for quality.
    model_history=[x for x in observations if x.model==model and x.analysis_requests>0]
    in_per=max(20000,median(x.analysis_input/x.analysis_requests for x in model_history)*2 if model_history else 0)
    out_per=max(4000,median(x.analysis_output/x.analysis_requests for x in model_history)*2 if model_history else 0)
    recommended['analysis_input_reserve']=round_up((admitted+2)*in_per,10000)
    recommended['analysis_output_reserve']=round_up((admitted+2)*out_per,1000)
    time_rate=median((x.collection_seconds or x.elapsed)/x.collection for x in observations if x.elapsed>0) if any(x.elapsed>0 for x in observations) else 1.5
    analysis_rates=[x.analysis_seconds/x.analysis_requests for x in model_history if x.analysis_seconds>0]
    reserve=round_up(max(180,(admitted+2)*max(45,median(analysis_rates)*1.5 if analysis_rates else 0)),60)
    recommended['analysis_time_reserve']=reserve
    recommended['timeout_seconds']=max(defaults.timeout_seconds,round_up(recommended['collection_limit']*time_rate*1.25+reserve,60))
    reply_share=.30
    yield_history=[x for x in observations if x.split_yield_known and x.top_pages>=10 and x.reply_pages>=5]
    if yield_history:
        top_rate=sum(x.top_page_matches for x in yield_history)/sum(x.top_pages for x in yield_history)
        reply_rate=sum(x.extra_reply_matches for x in yield_history)/sum(x.reply_pages for x in yield_history)
        if reply_rate>1.3*top_rate and sum(x.extra_reply_matches for x in yield_history)>=2: reply_share=.40
        elif top_rate>0 and reply_rate<.5*top_rate: reply_share=.25
    recommended.update(adaptive_reply_allocation=True,reply_budget_share=reply_share)
    objective_collection=recommended['collection_limit']
    # Let deliberately changed global budgets recalibrate dependent automatic settings.
    # Retain the objective-derived estimate for mismatch warnings.
    effective_collection=overrides.get('collection_limit',min(HARD_LIMITS.collection_limit,objective_collection))
    affordable=min(HARD_LIMITS.max_videos-1,max(0,int(max(0,effective_collection-10)/(rate*1.2))))
    if 'collection_limit' in overrides:
        breadth=max(1,affordable)
        recommended['max_videos']=max(2,breadth+1)
        recommended['search_limit']=min(HARD_LIMITS.search_limit,max(1,ceil(breadth/2)))
        recommended['videos_per_candidate']=max(1,ceil(breadth/4))
        recommended['candidate_collection_requests']=max(1,round_up(effective_collection/4,25))
        recommended['timeout_seconds']=max(defaults.timeout_seconds,round_up(effective_collection*time_rate*1.25+reserve,60))
    capped={}
    if planned!=uncapped_plan: capped['planned_followup_videos']={'requested':uncapped_plan,'allowed':planned} 
    for key,(_,low,high,_) in FIELDS.items():
        high=min(high,HARD_LIMITS.as_dict().get(key,high))
        raw=recommended[key]
        recommended[key]=bounded(raw,low,high)
        if raw!=recommended[key]: capped[key]={'requested':raw,'allowed':recommended[key]}
    # Coherent computed defaults under hard ceilings. User overrides are validated separately.
    recommended['analysis_reserve']=min(recommended['analysis_reserve'],overrides.get('model_requests',recommended['model_requests'])-1)
    for key,total in [('analysis_input_reserve','input_tokens'),('analysis_output_reserve','output_tokens'),('analysis_time_reserve','timeout_seconds')]:
        recommended[key]=min(recommended[key],overrides.get(total,recommended[total])//2)
    recommended['max_output_tokens']=min(recommended['max_output_tokens'],overrides.get('output_tokens',recommended['output_tokens']))
    recommended['scan_batch_pages']=min(recommended['scan_batch_pages'],page_depth,overrides.get('candidate_collection_requests',recommended['candidate_collection_requests']),effective_collection)
    recommended['candidate_collection_requests']=min(recommended['candidate_collection_requests'],effective_collection)
    recommended['searches_per_candidate']=min(recommended['searches_per_candidate'],max(1,overrides.get('search_limit',recommended['search_limit'])))
    recommended['videos_per_candidate']=min(recommended['videos_per_candidate'],max(1,overrides.get('max_videos',recommended['max_videos'])-1))
    values=base.model_dump()
    values.update(recommended); values.update(overrides)
    derived={'initial_comments','collection_limit','search_limit','max_videos','candidate_collection_requests','videos_per_candidate',
             'model_requests','analysis_reserve','input_tokens','output_tokens','max_evidence','analysis_input_reserve','analysis_output_reserve',
             'analysis_time_reserve','timeout_seconds','adaptive_reply_allocation','reply_budget_share'}
    historical={'collection_limit','candidate_collection_requests','timeout_seconds'}
    if 'collection_limit' in overrides: historical.update(('search_limit','max_videos','videos_per_candidate'))
    if model_history: historical.update(('analysis_time_reserve','analysis_input_reserve','analysis_output_reserve'))
    origins={}
    for k in recommended:
        if k in overrides: origins[k]='manual override'
        elif k=='reply_budget_share' and yield_history: origins[k]='historical calibration'
        elif k in historical and observations and k!='reply_budget_share': origins[k]='historical calibration and objectives'
        elif k in derived or recommended[k]!=getattr(defaults,k,None): origins[k]='adaptive calculation'
        elif k in PROFILES[profile]: origins[k]='profile'
        else: origins[k]='application default'
    attempted=sum(x.automatic_attempted for x in observations)
    sufficient=sum(x.automatic_sufficient for x in observations)
    trace={'method':'adaptive-v1','profile':profile,'manual_accounts':manual_count,'planned_followup_videos':planned,
           'comparable_reports':len(observations),'budget_limited_reports':sum(x.budget_limited for x in observations),
           'objective_collection_estimate':objective_collection,'estimated_affordable_videos':affordable,
           'historical_automatic_coverage':{'attempted':attempted,'sufficient':sufficient},
           'candidate_ceiling_at_observed_rate':ceil(base.automatic_target*attempted/sufficient) if sufficient and base.automatic_target else None,
           'historical_split_reply_yield_reports':len(yield_history),
           'estimated_collection_requests_per_video':round(rate,2),'contingency_fraction':.2,
           'recommended':recommended,'origins':origins,
           'capped':capped,'overrides':sorted(overrides),
           'objectives':{'automatic_target':base.automatic_target,'maximum_candidates':base.maximum_candidates,'manual_count':manual_count,
                         'minimum_comments':base.min_additional_comments,'minimum_videos':base.min_additional_videos,
                         'desired_comments':base.desired_additional_comments,'desired_videos':base.desired_additional_videos,'scope':base.search_scope},
           'notes':['Estimates are planning allowances, not predictions of evidence or provider costs.',
                    'Historical data are limited to similar live runs on the same channel; cold-start priors otherwise.',
                    'All approved limits remain fixed for this run.']}
    values['configuration_trace']=trace
    return Settings.model_validate(values)


def main():
    import argparse, json
    from pathlib import Path
    from aia.history import observation_from_json
    parser=argparse.ArgumentParser(description='Calculate investigation budgets offline from objectives and an optional prior report.')
    parser.add_argument('--report',type=Path)
    parser.add_argument('--profile',choices=list(PROFILES),default='Balanced')
    parser.add_argument('--target',type=int)
    parser.add_argument('--maximum',type=int)
    parser.add_argument('--manual',type=int)
    args=parser.parse_args()
    h=[]; channel=None; model=None; values={}
    manual=args.manual
    if args.report:
        data=args.report.read_bytes(); obs=observation_from_json(data); r=json.loads(data)
        h=[obs]; channel=obs.channel_id; model=obs.model
        keys=('automatic_target','maximum_candidates','search_scope','min_additional_comments','min_additional_videos','desired_additional_comments','desired_additional_videos')
        values={k:r['settings'][k] for k in keys if k in r['settings']}
        if manual is None: manual=sum(o.get('origin')=='user' for o in r.get('outcomes',[]))
    if args.target is not None:
        values['automatic_target']=args.target
        if args.maximum is None: values['maximum_candidates']=2*args.target
    if args.maximum is not None: values['maximum_candidates']=args.maximum
    s=recommend(Settings(video_url='demo',**values),args.profile,manual or 0,h,channel,model)
    print(json.dumps({'settings':{k:getattr(s,k) for k in FIELDS},'trace':s.configuration_trace},indent=2))

if __name__=='__main__': main()
