"""Local Streamlit workspace; user objectives precede strategy execution."""
import asyncio
import json
from html import escape
from aia.presentation import assessment_label, activity_state, activity_html
from pathlib import Path
from urllib.parse import urlsplit
import streamlit as st
from aia.config import Settings, configuration_notes
from aia.completion import PROFILES
from aia.jobs import Worker, Journal, preview, environment
from aia.limits import HARD_LIMITS
from aia.quota import DailyQuota
from aia.reporting.writer import html_report,json_report
from aia.platforms.urls import video_id
from aia.errors import AIAError

def show_report(r,journal=None):
    st.subheader('Investigation report')
    st.write(r['stop_reason'])
    if r.get('completion_reason'):
        st.caption('Discovery completion: '+r['completion_reason'].replace('_',' ')+' · Finalization: '+r.get('finalization_status','unknown').replace('_',' '))
        with st.expander('Completion objectives and progress',expanded=True):
            st.json({'approved':r.get('approved_completion_contract'),'progress':r.get('completion_progress'),'objectives_achieved':r.get('final_objectives_achieved'),'analysis':r.get('analysis_completion'),'finalization_status':r.get('finalization_status')},expanded=False)
    if r.get('plan'):
        with st.expander('Investigation strategy',expanded=True): st.json(r['plan'],expanded=False)
    if r.get('strategy_decisions'):
        with st.expander('Deterministic collection operations'): st.json(r['strategy_decisions'],expanded=False)
    if r.get('limiting_resources'): st.caption('Reached limits: '+', '.join(r['limiting_resources']))
    if r.get('usage',{}).get('discovery_stop'): st.caption('Discovery stopped because: '+r['usage']['discovery_stop'])
    for error in r['errors']:
        st.warning(error)
    if 'shared_discovery' in r:
        with st.expander('Shared discovery history'):
            st.json(r['shared_discovery'])
    tabs=st.tabs(['Overview','Collective','Coverage','Evidence','Usage','Execution trace'])
    with tabs[0]:
        st.subheader('Investigation Findings Overview')
        if not r['outcomes']:st.info('No accounts reached analysis. See Coverage for candidate qualification.')
        for item in r['outcomes']:
            label,color=assessment_label(item,r)
            with st.container(border=True):
                st.markdown(f'<div style="font-weight:600;font-size:16px">{escape(item["account"]["display_name"])}</div><div style="font-size:13px;color:#657181">{item["additional_comments"]} additional comments · {item["additional_videos"]} videos</div><div style="color:{color};font-weight:600;margin:8px 0">● &nbsp;{label}</div>',unsafe_allow_html=True)
                with st.expander('Supporting evidence and assessment'):

                    st.write(f"{'Included' if item['origin']=='user' else 'Agent-selected'} · {item['additional_comments']} additional comments · {item['additional_videos']} videos")
                    if 'qualifying' in item: st.caption(f"Qualifying findings: {item['qualifying']} · Assessment status: {item.get('analysis_status','not run')}")
                    if item.get('specialist_reviews'):
                        st.write('Specialist evidence reviews');st.json(item['specialist_reviews'],expanded=False)
                    if item.get('assessment'):
                        st.text(item['assessment']['summary'])
                        st.write(item['assessment'].get('limitations',[]))
                        for finding in item['assessment']['findings']:
                            st.text(finding['observation']);st.text(finding['interpretation'])
                            st.dataframe(finding['citations'],hide_index=True)
                            st.write(finding['limitations'])
                    if item['errors']:
                        st.write(item['errors'])
                    if 'shared_discovery' in r:
                        st.caption('See shared discovery history for coverage and operation details.')
                        if item.get('final_additional_comments',item['additional_comments'])!=item['additional_comments']:
                            st.caption(f"Final shared evidence: {item['final_additional_comments']} comments across {item['final_additional_videos']} videos.")
                    else:
                        st.json(item['discovery'],expanded=False)
    with tabs[1]:
        if r['collective']:
            st.caption(r.get('collective_status','complete'))
            st.text(r['collective']['summary'])
            for finding in r['collective']['findings']:
                st.text(finding['observation']);st.text(finding['interpretation']);st.dataframe(finding['citations'],hide_index=True)
        else:
            st.info('No completed collective assessment.')
        st.json(r['participation'],expanded=False)
        st.subheader('Observed reply-to-thread relationships')
        st.dataframe(r.get('reply_interactions',[]),hide_index=True)
    with tabs[2]:
        if r.get('candidate_pool'):
            with st.expander('Numerical qualification and replacement pool'):st.dataframe(r['candidate_pool'],hide_index=True)
        st.dataframe([{'Video':x['video']['title'],'Mode':'Follow-up scan' if 'examined' in x else 'Sample',
                       'Examined':x.get('examined',x['sampled']),'Retained':x.get('retained',x['sampled']),
                       'Top-level examined':x.get('top_level_examined',x.get('top_level')),
                       'Replies examined':x.get('replies_examined',x.get('replies')),
                       'Top-level pages':x.get('top_level_pages'),'Reply requests':x.get('reply_pages'),'Top-level matches':x.get('top_level_matches'),'Embedded reply matches':x.get('embedded_reply_matches'),'Extra reply matches':x.get('extra_reply_matches'),
                       'Reported comment count':x.get('reported_video_comment_count'),
                       'Top-level exhausted':x.get('top_level_exhausted'),
                       'Unexamined replies in seen threads':x.get('unexamined_replies_in_seen_threads'),
                       'Complete':x['complete'],'Limitations':'; '.join(x['limitations'])} for x in r['coverage']],hide_index=True)
        st.caption('Video comment totals are provider metadata, not a count of top-level threads; examined and retained counts are different. Initial samples are not full scans.')
        if r.get('discovery_summary'):
            with st.expander('Discovery coverage summary'):
                st.json(r['discovery_summary'])
        st.write(r['limitations'])
    with tabs[3]:
        query=st.text_input('Filter evidence by text or ID').casefold()
        rows=[{'Evidence ID':x['evidence_id'],'Text':x['comment']['text'],'Video':x['comment']['discussion_id'],'Time':x['comment']['published_at'],'Link':x['comment']['source_url']} for x in r['evidence'] if query in (x['evidence_id']+' '+x['comment']['text']).casefold()]
        st.dataframe(rows,hide_index=True,column_config={'Link':st.column_config.LinkColumn('Source')})
    with tabs[4]:
        st.json(r['usage'])
        if r.get('tuning_metrics'):
            with st.expander('Live-run tuning measurements',expanded=True):st.json(r['tuning_metrics'],expanded=False)
        if r.get('progress_log'):
            with st.expander('Objective progress and operation resource deltas'):st.json(r['progress_log'],expanded=False)
        with st.expander('Approved settings and resource limits'): st.json(r['settings'],expanded=False)
    with tabs[5]:
        trace=journal.model_trace() if journal else {'calls':[]}
        calls=trace['calls']
        st.caption('Model requests in chronological order. Unresolved usage is not counted as known tokens.')
        st.dataframe([{'Call':c['call_id'],'Role':c['role'],'Target':c['target'],'Start (UTC)':c['start'],'End (UTC)':c.get('end'),'Duration (s)':c.get('result',{}).get('duration_seconds'),'Input':c.get('result',{}).get('input_tokens'),'Output':c.get('result',{}).get('output_tokens'),'Cache hit tokens':c.get('result',{}).get('cached_input_tokens'),'Cache write tokens':c.get('result',{}).get('cache_write_tokens'),'Estimated USD':c.get('estimated_cost_usd'),'Total %':c.get('percent_of_reported_tokens'),'Status':c['status']} for c in calls],hide_index=True)
        if calls:
            index=st.selectbox('Inspect model request',range(len(calls)),format_func=lambda i:f"{calls[i]['call_id']} · {calls[i]['role']} · {calls[i].get('target') or 'investigation'}")
            st.json(calls[index],expanded=False)
        st.download_button('Download execution trace',json.dumps(trace,ensure_ascii=False,indent=2),'execution_trace.json','application/json')
    a,b=st.columns(2)
    a.download_button('Download JSON',json_report(r),'investigation.json','application/json')
    b.download_button('Download HTML',html_report(r),'investigation.html','text/html')


def show_approval(journal,worker):
    data=journal.get('approval')
    if not data:return
    p,c=data['plan'],data['contract']
    st.subheader('Review')
    st.markdown('**Strategy**')
    st.write(p['objective'])
    st.caption('No follow-up collection is performed until approved. Time spent reviewing does not consume the execution time allowance.')
    st.write('Methods: '+', '.join(p['methods'])+' · Scope: '+p['scope'])
    st.write(p['rationale']); st.write(p['coverage_goal'])
    st.markdown('**Evidence criteria**')
    st.write(p['evidence_criteria'])
    st.write('Qualifying criteria: '+p['qualifying_criteria'])
    st.caption('Completion mode: '+c['mode'].replace('_',' ')+' · '+('Full accessible discussions' if c['full_coverage'] else 'Progressive coverage'))
    st.markdown('**Collection instructions**')
    st.write(p.get('stages',[]))
    st.markdown('**Analysis instructions**')
    for field,label in [('account_analysis_instructions','Account analysis'),('factual_analysis_instructions','Factual verification'),('collective_analysis_instructions','Collective analysis')]:
        if p.get(field):st.write(label+': '+p[field])
    with st.expander('Full strategy'):st.json(p,expanded=False)
    with st.form('aia_approval_'+worker.id):
        values={}
        if c['mode']!='original_only':
            cols=st.columns(2)
            values['discussion_target']=cols[0].number_input('Initial discussion coverage',1,5000,c['discussion_target'])
            values['minimum_additional_comments']=cols[1].number_input('Minimum additional comments per account',0,10000,c['minimum_additional_comments'])
            values['minimum_additional_videos']=cols[0].number_input('Minimum additional videos per account',0,5000,c['minimum_additional_videos'])
            if c['mode']=='evidence_or_coverage':
                values['maximum_coverage']=cols[1].number_input('Maximum discussion coverage',1,5000,c.get('maximum_coverage') or c['discussion_target'])
                values['expansion_increment']=cols[0].number_input('Expansion increment',1,5000,max(1,c.get('expansion_increment',1)))
                values['reserve_candidates']=cols[1].number_input('Additional qualified candidates to retain',0,100,c.get('reserve_candidates',0))
            if c['search_topics']:
                values['search_topics']=cols[1].number_input('Distinct topical queries to explore',1,100,c['search_topics'])
                values['search_pages_per_topic']=cols[0].number_input('Result pages per topical query',1,50,c['search_pages_per_topic'])
        st.caption('Numerical floors supplement the specialist evidence criteria; they do not establish a qualifying finding.')
        if st.form_submit_button('Approve and continue',type='primary'):
            try:worker.approve(values);st.success('Strategy approved.')
            except (ValueError,AIAError) as exc:st.error(str(exc))


def dashboard(journal,worker=None):
    status=journal.get('status','unknown')
    events=journal.events(200)
    report=journal.get('report')
    usage=events[-1]['usage'] if events else (report['usage'] if report else {})
    phase=events[-1]['details'].get('terminal_phase',usage.get('phase')) if events and status in {'failed','cancelled'} else usage.get('phase')
    st.markdown(activity_html(*activity_state(status,phase,bool(events and events[-1]['event']=='finalizing'),(report or {}).get('completion_progress'))),unsafe_allow_html=True)
    if worker and status in {'created','running','awaiting_approval'} and st.button('Cancel investigation'):
        worker.cancel()
    if status=='awaiting_approval' and worker:
        show_approval(journal,worker)
    st.subheader('Investigation progress')
    cfg=journal.get('settings',{})
    metrics=st.columns(4)
    for c,(key,title,limit) in zip(metrics,[('search_requests','Search requests','search_limit'),('collection_requests','Collection requests','collection_limit'),('model_requests','Model requests','model_requests'),('elapsed_seconds','Elapsed time (Minutes)','timeout_seconds')]):
        c.metric(title,f"{usage.get(key,0)/60:.1f} / {cfg.get(limit,0)/60:.1f}" if key=='elapsed_seconds' else f"{usage.get(key,0)} / {cfg.get(limit,'—')}")
    if report:
        metrics=st.columns(4)
        metrics[0].metric('Numerically qualified accounts',f"{report.get('completion_progress',{}).get('numerically_qualified_accounts',report['automatic_sufficient'])} / {report.get('completion_progress',{}).get('numeric_target_with_reserves',cfg['automatic_target'])}")
        metrics[1].metric('Candidates attempted',f"{report['automatic_attempted']} / {cfg['maximum_candidates']}")
        metrics[2].metric('Replacements',report['replacements'])
        metrics[3].metric('Included with sufficient evidence',sum(x['origin']=='user' and x['status']=='sufficient' for x in report['outcomes']))
        progress=report.get('completion_progress',{})
        if progress.get('mode') and progress.get('discussion_target'):
            st.progress(min(1,len(progress.get('terminal_video_ids',[]))/progress['discussion_target']))
            st.caption(f"Discussion coverage: {len(progress.get('terminal_video_ids',[]))} / {progress['discussion_target']} attempted to a terminal state · {len(progress.get('complete_video_ids',[]))} complete · Maximum: {progress.get('maximum_coverage',progress['discussion_target'])}")
        coverage=report.get('coverage',[])
        scans=[x for x in coverage if 'examined' in x]
        # Live page events may be newer than the most recent full report checkpoint.
        latest={x['video']['native_id']:x for x in scans}
        for event in events:
            if event['event']=='scan_progress': latest[event['details']['video']]=event['details']
        if latest:
            scan_metrics=st.columns(3)
            scan_metrics[0].metric('Follow-up comments examined',sum(x['examined'] for x in latest.values()))
            scan_metrics[1].metric('Follow-up records retained',sum(x['retained'] for x in latest.values()))
            scan_metrics[2].metric('Videos scanned',len(latest))
    with st.expander('Model usage and resource limits'):
        st.caption('YouTube estimates separate search calls from other read quota units; check your Cloud project for actual quota.')
        st.json(usage,expanded=True)
    st.subheader('Activity log')
    st.dataframe([{'Time':e['time'][11:19],'Agent':e['role'],'Event':e['event'],'Task':e['message'],'Target':e['target'] or '', 'Details':str({k:v for k,v in e['details'].items() if k not in {'request','response','output','raw_usage','visible_evidence_ids'}})[:500]} for e in reversed(events)],hide_index=True,height=350)
    if worker and status in {'finished','cancelled','failed'} and st.session_state.get('running_view'):
        st.session_state['running_view']=False
        st.session_state['switch_to_report']=True
        st.rerun()
    if status in {'finished','cancelled','failed'} or worker is None:
        if journal.get('error'):
            st.error(journal.get('error'))
        if report:
            show_report(report,journal)
        elif status=='running' and worker is None:
            st.info('Stored activity only. A previous process may have stopped before completion.')


live_dashboard=st.fragment(run_every=1.0)(dashboard)


def resource_form():
    defaults=Settings(video_url='demo');values={}
    with st.expander('AI analysis and model settings',expanded=False):
        st.caption('Direct AI impact · These settings affect the number of analytical tasks or the model used.')
        a,b=st.columns(2)
        values['final_individual']=a.checkbox('Account analysis',value=True)
        values['final_collective']=b.checkbox('Collective analysis',value=True)
        values['factual_analysis']=a.checkbox('Factual verification when relevant',value=True)
        values['web_verification']=b.checkbox('Allow hosted web research',value=True,help='Hosted web-search fees are separate from model token charges.')
        st.caption('Blank roles inherit AIA_MODEL from .env.')
        cols=st.columns(2)
        for i,(role,label) in enumerate([('strategist','Strategist'),('individual','Account analysis'),('factual','Factual verification'),('collective','Collective analysis')]):
            values[role+'_model']=cols[i%2].text_input(label+' model',key='aia5_model_'+role).strip()
        values['prompt_cache_mode']=st.selectbox('Prompt caching',['Auto','Implicit','Explicit'],help='Auto uses explicit reusable prefixes only when the selected model and SDK support them. Cache hits are not guaranteed.').lower()
    with st.expander('Advanced resource limits',expanded=False):
        st.caption('Independent safety allowances for one run, not completion criteria or a purchased token balance. Changing depth does not change these limits.')
        def fields(rows):
            cols=st.columns(2)
            for i,(field,label,lo,hi) in enumerate(rows):
                values[field]=cols[i%2].number_input(label,lo,hi,int(getattr(defaults,field)),key='aia5_limit_'+field)
        st.markdown('**OpenAI model usage**')
        st.caption('Direct AI impact · Request and token ceilings, preparation limits, and repair allowances.')
        fields([('model_requests','Model requests',1,HARD_LIMITS.model_requests),('input_tokens','Input tokens',5000,HARD_LIMITS.input_tokens),('output_tokens','Output tokens',512,HARD_LIMITS.output_tokens),('max_output_tokens','Maximum output tokens per response',256,HARD_LIMITS.max_output_tokens),('context_chars','Maximum prepared context characters',3000,HARD_LIMITS.context_chars),('agent_turns','SDK turns per factual task',1,500),('model_retries','Model repair allowance',0,5),('analysis_reserve','Protected analysis model requests',0,5000),('analysis_input_reserve','Protected analysis input tokens',0,20000000),('analysis_output_reserve','Protected analysis output tokens',0,10000000)])
        if st.checkbox('Set estimated token spending limit',key='aia5_cost'):
            values['input_price']=st.number_input('Input price (USD per million tokens)',min_value=0.0,value=1.0,step=0.01)
            values['output_price']=st.number_input('Output price (USD per million tokens)',min_value=0.0,value=5.0,step=0.01)
            values['cache_write_price']=st.number_input('Cache-write price (USD per million tokens)',min_value=0.0,value=1.25,step=0.01)
            values['cached_input_price']=st.number_input('Cache-hit price (USD per million tokens)',min_value=0.0,value=0.05,step=0.01)
            values['spending_limit']=st.number_input('Maximum estimated token spending (USD)',min_value=0.01,value=1.0)
            st.caption('Supply your actual rates (highest applicable rate for each category if models differ). These example values are not current model pricing. Disable hosted web research for the token-only ceiling. Estimates are not provider billing guarantees.')
        st.divider();st.markdown('**YouTube API resources**')
        fields([('collection_limit','YouTube collection requests',1,HARD_LIMITS.collection_limit),('search_limit','YouTube search requests',0,HARD_LIMITS.search_limit),('daily_collection_limit','Local daily collection allowance',0,100000),('daily_search_limit','Local daily search allowance',0,10000),('initial_comments','Initial discussion sample',1,10000),('initial_reply_requests','Initial extra reply requests',0,1000),('followup_pages','Top-level pages per video',1,10000),('followup_reply_requests','Extra reply requests per video',0,10000),('scan_batch_pages','Top-level pages per visit',1,100),('search_results','Results per search request',1,50),('retries','Additional YouTube retry attempts',0,HARD_LIMITS.retries)])
        st.caption('Reload the video if its sample or retry settings change. Local daily counters use Pacific quota days. Provider quotas remain authoritative.')
        if Path('outputs/.aia_quota_pacific.sqlite3').exists():
            try:st.json(DailyQuota('outputs/.aia_quota_pacific.sqlite3',values['daily_search_limit'],values['daily_collection_limit']).snapshot(),expanded=False)
            except Exception:st.warning('Local daily usage unavailable.')
        st.divider();st.markdown('**Operational settings**')
        st.caption('No direct model calls · These settings control local execution and data retention.')
        fields([('max_videos','Maximum visited video bundles',1,HARD_LIMITS.max_videos),('max_evidence','Maximum retained evidence records',500,HARD_LIMITS.max_evidence),('cache_retention_hours','Temporary cache retention (hours)',1,24)])
        cols=st.columns(2)
        for i,(field,label,lo,hi) in enumerate([('timeout_seconds','Total investigation time (minutes)',1,1440),('analysis_time_reserve','Protected analysis time (minutes)',0,240),('model_timeout_seconds','Model request timeout (minutes)',1,30)]):
            values[field]=60*cols[i%2].number_input(label,lo,hi,int(getattr(defaults,field)/60),key='aia5_limit_'+field)
        values['cache_enabled']=st.checkbox('Temporary YouTube response cache',value=True,help='The raw response cache is removed after the investigation. Reports and execution traces are saved locally.')
    return values


def main():
    st.set_page_config(page_title='AIA — Investigation workspace',layout='wide')
    st.title('Authenticity Investigation Agent')
    worker=st.session_state.get('worker')
    if worker and worker.journal.get('status') in {'created','running','awaiting_approval'}:
        live_dashboard(worker.journal,worker);return
    if worker and st.session_state.get('running_view'):
        st.session_state['running_view']=False;st.session_state['switch_to_report']=True
    if st.session_state.pop('switch_to_report',False):st.session_state['workspace']='Current / previous investigation'
    current=st.sidebar.radio('Workspace',['New investigation','Current / previous investigation'],key='workspace')
    if current=='Current / previous investigation':
        paths=sorted(Path('outputs').glob('*/investigation.sqlite3'),key=lambda p:p.stat().st_mtime,reverse=True)
        if paths:
            path=st.selectbox('Saved investigation',paths,format_func=lambda p:p.parent.name)
            if st.button('Open saved investigation'):st.session_state['saved_path']=str(path)
            saved=st.session_state.get('saved_path')
            if saved:dashboard(Journal(saved),worker if worker and str(worker.journal.path)==saved else None)
            elif worker:dashboard(worker.journal,worker)
        else:st.info('No saved investigations.')
        return
    st.markdown(activity_html(*activity_state('idle',None)),unsafe_allow_html=True)
    url=st.text_input('YouTube video URL',placeholder='https://www.youtube.com/watch?v=...')
    load=st.button('Load video',disabled=not url.strip())
    saved=st.session_state.get('loaded_video')
    # Clear stale selections on URL changes, including when the user returns to a previous URL.
    if saved and saved[0]!=url:
        st.session_state.pop('loaded_video',None);saved=None
        for key in list(st.session_state):
            if key.startswith('aia5_selection_'):del st.session_state[key]
    if load:
        try:
            # Read already chosen advanced settings without rendering the advanced section above the URL.
            base=Settings(video_url=url,**{f:st.session_state['aia5_limit_'+f] for f in ('initial_comments','initial_reply_requests','retries','collection_limit','daily_collection_limit','daily_search_limit') if 'aia5_limit_'+f in st.session_state})
            with st.spinner('Loading video information and discussion...'):
                bundle,usage=asyncio.run(preview(base,False))
            saved=(url,bundle,usage,base.initial_comments,base.initial_reply_requests,base.retries)
            st.session_state['loaded_video']=saved
            for key in list(st.session_state):
                if key.startswith('aia5_selection_'):del st.session_state[key]
        except Exception as exc:st.error(str(exc) if isinstance(exc,(AIAError,ValueError)) else f'Video loading failed ({type(exc).__name__})')
    if not saved:
        st.info('Load a video to begin the investigation.')
        resource_form();return
    _,bundle,usage,loaded_comments,loaded_replies,loaded_retries=saved
    d=bundle.discussion
    c1,c2=st.columns([1,3])
    thumb=d.thumbnail_url
    if thumb and urlsplit(thumb).scheme=='https' and urlsplit(thumb).hostname in {'i.ytimg.com','img.youtube.com'}:c1.image(thumb,use_container_width=True)
    c2.subheader(d.title);c2.write(d.community or 'Channel unavailable')
    c2.caption('Uploaded '+(d.published_at.strftime('%Y-%m-%d %H:%M UTC') if d.published_at else '—'))
    c2.caption(f'{d.comment_count:,} comments' if d.comment_count is not None else 'Comment count unavailable')
    c2.caption(f'{d.like_count:,} likes' if d.like_count is not None else 'Like count unavailable')
    if bundle.limitations:st.caption('; '.join(bundle.limitations))
    guidance=st.text_area('What do you want to find out?',placeholder='Investigate whether accounts participating in this discussion repeatedly promote the same claims across previous videos published by this channel.',max_chars=20000,height=130)
    st.markdown('<h3 style="margin-bottom:0">Manual Selection <span style="font-size:14px;color:#657181;font-weight:400;margin-left:8px">Optional</span></h3>',unsafe_allow_html=True)
    st.caption('Accounts that must be included in the investigation')
    comments={c.key:c for c in bundle.comments}; identified={k:c for k,c in comments.items() if c.author}
    accounts={c.author.key:c.author for c in identified.values()}
    fmt_account=lambda k:accounts[k].display_name+' · '+k
    fmt_comment=lambda k:f'{comments[k].author.display_name if comments[k].author else "Unknown author"} · {comments[k].score or 0} likes · {comments[k].text[:160]}'
    a,b=st.columns(2)
    selected_accounts=a.multiselect('Accounts',list(accounts),format_func=fmt_account,max_selections=100,key='aia5_selection_accounts')
    selected_comments=b.multiselect('Comments',list(identified),format_func=fmt_comment,max_selections=100,key='aia5_selection_comments',help='Only comments with stable author IDs can be used to include an account.')
    with st.container(border=True,key='aia_exclusion'):
        st.markdown('<style>div.st-key-aia_exclusion{background:rgba(100,116,139,.055);border-radius:9px;padding:10px}</style>',unsafe_allow_html=True)
        st.subheader('Exclude from the investigation')
        a,b=st.columns(2)
        excluded_accounts=a.multiselect('Accounts',list(accounts),format_func=fmt_account,key='aia5_selection_ex_accounts')
        excluded_comments=b.multiselect('Comments',list(comments),format_func=fmt_comment,key='aia5_selection_ex_comments')
    st.divider()
    st.subheader('Agent-selected accounts')
    config_defaults=Settings(video_url='demo')
    a,b=st.columns(2)
    target=a.number_input('Initial target',0,100,config_defaults.automatic_target,help='Additional accounts to assess, separate from included accounts.')
    maximum=b.number_input('Maximum accounts',0,HARD_LIMITS.maximum_candidates,config_defaults.maximum_candidates,help='Initial target + replacements.')
    priority=st.radio('Account selection priority',['Most likes','Relevance order'],index=0,horizontal=True)
    effort=st.selectbox('Included account investigation effort',['Standard','Extended','Maximum'],index=1,help='The strategy defines appropriate coverage and stopping criteria for the selected effort.')
    st.divider()
    st.subheader('Investigation depth')
    profile=st.radio('Depth profile',['Quick','Balanced','Thorough'],index=1,horizontal=True).lower()
    defaults=PROFILES[profile]
    st.caption(f"Starting coverage: {defaults['discussion_target']} discussions · Expand by {defaults['expansion_increment']} to {defaults['maximum_coverage']} if approved. Python performs evidence collection and qualification without model calls.")
    objective_values={'depth_profile':profile}
    mode=st.selectbox('Completion mode',['Strategist chooses','Evidence-driven coverage','Fixed coverage','Original discussion only'])
    objective_values['completion_mode']={'Strategist chooses':None,'Evidence-driven coverage':'evidence_or_coverage','Fixed coverage':'fixed_coverage','Original discussion only':'original_only'}[mode]
    if mode!='Original discussion only' and st.checkbox('Customize investigation objectives'):
        a,b,c=st.columns(3)
        objective_values['discussion_target']=a.number_input('Initial discussion coverage',1,5000,defaults['discussion_target'],key='coverage_'+profile)
        if mode!='Fixed coverage':
            objective_values['expansion_increment']=b.number_input('Expansion increment',1,5000,defaults['expansion_increment'],key='expansion_'+profile)
            objective_values['maximum_coverage']=c.number_input('Maximum discussion coverage',1,5000,defaults['maximum_coverage'],key='maxcoverage_'+profile)
        objective_values['search_topics']=a.number_input('Distinct topical queries to explore',1,100,defaults['search_topics'],key='topics_'+profile)
        objective_values['search_pages_per_topic']=b.number_input('Result pages per topical query',1,50,defaults['search_pages_per_topic'],key='pages_'+profile)
        objective_values['reserve_candidates']=c.number_input('Qualified reserve candidates',0,100,config_defaults.reserve_candidates)
        if st.checkbox('Set numerical evidence floors (if applicable)'):
            objective_values['minimum_additional_comments']=a.number_input('Minimum additional comments per account',0,10000,defaults['minimum_additional_comments'])
            objective_values['minimum_additional_videos']=b.number_input('Minimum additional videos per account',0,5000,defaults['minimum_additional_videos'])
    st.caption('Indirect AI impact: more evidence may increase the context required for final analysis. Resource limits are independent.')
    review_strategy=st.checkbox('Review strategy before follow-up collection',value=True)
    if not review_strategy:st.warning('The Strategist may make mistakes or choose an unexpected investigation scope or method. Without review, collection proceeds automatically within configured limits. Review is recommended.')
    limits=resource_form()
    try:
        settings=Settings(video_url=url,instructions=guidance,selected_accounts=tuple(selected_accounts),selected_comments=tuple(selected_comments),
            excluded_accounts=tuple(excluded_accounts),excluded_comments=tuple(excluded_comments),automatic_target=target,maximum_candidates=maximum,
            ranking='score' if priority=='Most likes' else 'rank',included_effort=effort.lower(),**objective_values,**limits)
        from aia.selection import candidates
        manual,pool=candidates(bundle,settings)
    except (ValueError,AIAError) as exc:st.error(str(exc));return
    for note in configuration_notes(settings):st.warning(note)
    reload_needed=(settings.initial_comments,settings.initial_reply_requests,settings.retries)!=(loaded_comments,loaded_replies,loaded_retries)
    if reload_needed:st.warning('Initial discussion settings changed. Load the video again before starting.')
    if usage['collection_requests']>=settings.collection_limit:st.warning('Collection allowance must leave room beyond loading the video.')
    if target and not pool:st.warning('No eligible agent-selected candidates remain in the loaded discussion.')
    ready=bool(guidance.strip() and (manual or (target and pool)) and not reload_needed and usage['collection_requests']<settings.collection_limit)
    if st.button('Plan investigation' if review_strategy else 'Start investigation',type='primary',disabled=not ready):
        try:
            worker=Worker(settings,False,bundle,usage,review_strategy=review_strategy)
            st.session_state['worker']=worker;st.session_state['running_view']=True
            st.session_state['saved_path']=str(worker.journal.path);worker.start();st.rerun()
        except Exception as exc:st.error(str(exc) if isinstance(exc,AIAError) else f'Could not start investigation ({type(exc).__name__})')
