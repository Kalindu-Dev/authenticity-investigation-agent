"""Local Streamlit workspace; user objectives precede strategy execution."""
import asyncio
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

def show_report(r):
    st.subheader('Investigation report')
    st.write(r['stop_reason'])
    if r.get('completion_reason'):
        st.caption('Discovery completion: '+r['completion_reason'].replace('_',' ')+' · Finalization: '+r.get('finalization_status','unknown').replace('_',' '))
        with st.expander('Completion objectives and progress',expanded=True):
            st.json({'approved':r.get('approved_completion_contract'),'progress':r.get('completion_progress'),'objectives_achieved':r.get('final_objectives_achieved'),'analysis':r.get('analysis_completion'),'finalization_status':r.get('finalization_status')},expanded=False)
    if r.get('plan'):
        with st.expander('Investigation strategy',expanded=True): st.json(r['plan'],expanded=False)
    if r.get('strategy_decisions'):
        with st.expander('Strategy decisions'): st.json(r['strategy_decisions'],expanded=False)
    if r.get('limiting_resources'): st.caption('Reached limits: '+', '.join(r['limiting_resources']))
    if r.get('usage',{}).get('discovery_stop'): st.caption('Discovery stopped because: '+r['usage']['discovery_stop'])
    for error in r['errors']:
        st.warning(error)
    if 'shared_discovery' in r:
        with st.expander('Shared discovery history'):
            st.json(r['shared_discovery'])
    tabs=st.tabs(['Individual','Collective','Coverage','Evidence','Usage'])
    with tabs[0]:
        for item in r['outcomes']:
            with st.expander(item['account']['display_name']+' — '+item['status']):
                st.write(f"{'Included' if item['origin']=='user' else 'Agent-selected'} · {item['additional_comments']} additional comments · {item['additional_videos']} videos")
                if 'qualifying' in item: st.caption(f"Qualifying findings: {item['qualifying']} · Assessment status: {item.get('analysis_status','not run')}")
                if item.get('specialist_reviews'):
                    st.write('Specialist evidence reviews');st.json(item['specialist_reviews'],expanded=False)
                if item.get('assessment'):
                    st.text(item['assessment']['summary'])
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
    a,b=st.columns(2)
    a.download_button('Download JSON',json_report(r),'investigation.json','application/json')
    b.download_button('Download HTML',html_report(r),'investigation.html','text/html')


def show_approval(journal,worker):
    data=journal.get('approval')
    if not data:return
    p,c=data['plan'],data['contract']
    st.subheader('Review investigation strategy')
    st.write(p['objective'])
    st.caption('No follow-up collection is performed until approved. Time spent reviewing does not consume the execution time allowance.')
    st.write('Methods: '+', '.join(p['methods'])+' · Scope: '+p['scope'])
    st.write(p['rationale']); st.write(p['coverage_goal'])
    st.write('Evidence criteria: '+p['evidence_criteria'])
    st.write('Qualifying criteria: '+p['qualifying_criteria'])
    st.caption('Completion mode: '+c['mode'].replace('_',' ')+' · '+('Full accessible discussions' if c['full_coverage'] else 'Progressive coverage'))
    with st.expander('Full strategy'):st.json(p,expanded=False)
    with st.form('aia_approval_'+worker.id):
        values={}
        if c['mode']!='original_only':
            cols=st.columns(2)
            values['discussion_target']=cols[0].number_input('Discussion coverage target',1,5000,c['discussion_target'])
            values['minimum_additional_comments']=cols[1].number_input('Minimum additional comments per account',0,10000,c['minimum_additional_comments'])
            values['minimum_additional_videos']=cols[0].number_input('Minimum additional videos per account',0,5000,c['minimum_additional_videos'])
            if c['search_topics']:
                values['search_topics']=cols[1].number_input('Distinct topical queries to explore',1,100,c['search_topics'])
                values['search_pages_per_topic']=cols[0].number_input('Result pages per topical query',1,50,c['search_pages_per_topic'])
        st.caption('Numerical floors supplement the specialist evidence criteria; they do not establish a qualifying finding.')
        if st.form_submit_button('Approve strategy and continue',type='primary'):
            try:worker.approve(values);st.success('Strategy approved.')
            except (ValueError,AIAError) as exc:st.error(str(exc))


def dashboard(journal,worker=None):
    status=journal.get('status','unknown')
    st.subheader('Investigation activity')
    st.write('Status: '+status.replace('_',' '))
    if worker and status in {'created','running','awaiting_approval'} and st.button('Cancel investigation'):
        worker.cancel()
    if status=='awaiting_approval' and worker:
        show_approval(journal,worker)
    events=journal.events(200)
    report=journal.get('report')
    usage=events[-1]['usage'] if events else (report['usage'] if report else {})
    cfg=journal.get('settings',{})
    metrics=st.columns(4)
    for c,(key,title,limit) in zip(metrics,[('search_requests','Search requests','search_limit'),('collection_requests','Collection requests','collection_limit'),('model_requests','Model requests','model_requests'),('elapsed_seconds','Elapsed minutes','timeout_seconds')]):
        c.metric(title,f"{usage.get(key,0)/60:.1f} / {cfg.get(limit,0)/60:.1f}" if key=='elapsed_seconds' else f"{usage.get(key,0)} / {cfg.get(limit,'—')}")
    if usage.get('phase'): st.caption('Current phase: '+usage['phase'])
    if report:
        metrics=st.columns(4)
        metrics[0].metric('Agent-selected target met',f"{report.get('agent_selected_target_met',report['automatic_sufficient'])} / {cfg['automatic_target']}")
        metrics[1].metric('Candidates attempted',f"{report['automatic_attempted']} / {cfg['maximum_candidates']}")
        metrics[2].metric('Replacements',report['replacements'])
        metrics[3].metric('Included with sufficient evidence',sum(x['origin']=='user' and x['status']=='sufficient' for x in report['outcomes']))
        progress=report.get('completion_progress',{})
        if progress.get('mode') and progress.get('discussion_target'):
            st.caption(f"Discussion coverage: {len(progress.get('terminal_video_ids',[]))} / {progress['discussion_target']} attempted to a terminal state · {len(progress.get('complete_video_ids',[]))} complete")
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
    st.dataframe([{'Time':e['time'][11:19],'Agent':e['role'],'Event':e['event'],'Task':e['message'],'Target':e['target'] or '', 'Details':str(e['details'])} for e in reversed(events)],hide_index=True,height=350)
    if worker and status in {'finished','cancelled','failed'} and st.session_state.get('running_view'):
        st.session_state['running_view']=False
        st.session_state['switch_to_report']=True
        st.rerun()
    if status in {'finished','cancelled','failed'} or worker is None:
        if journal.get('error'):
            st.error(journal.get('error'))
        if report:
            show_report(report)
        elif status=='running' and worker is None:
            st.info('Stored activity only. A previous process may have stopped before completion.')


live_dashboard=st.fragment(run_every=1.0)(dashboard)


def resource_form():
    defaults=Settings(video_url='demo')
    with st.expander('Advanced resource limits',expanded=False):
        st.caption('Independent safety allowances for one run, not completion criteria. They can still interrupt an investigation. Changing depth or objectives does not change them. Provider quotas still apply.')
        fields=[('collection_limit','YouTube collection requests',1,HARD_LIMITS.collection_limit),
                ('search_limit','YouTube search requests',0,HARD_LIMITS.search_limit),
                ('daily_collection_limit','Local daily collection allowance',0,100000),
                ('daily_search_limit','Local daily search allowance',0,10000),
                ('initial_comments','Initial discussion sample',1,10000),
                ('initial_reply_requests','Initial extra reply requests',0,1000),
                ('followup_pages','Top-level pages per video',1,10000),
                ('followup_reply_requests','Extra reply requests per video',0,10000),
                ('scan_batch_pages','Top-level pages per visit',1,100),
                ('search_results','Results per search request',1,50),
                ('max_videos','Maximum visited video bundles',1,HARD_LIMITS.max_videos),
                ('max_evidence','Maximum retained evidence records',500,HARD_LIMITS.max_evidence),
                ('model_requests','Model requests',1,HARD_LIMITS.model_requests),
                ('input_tokens','Input tokens',5000,HARD_LIMITS.input_tokens),
                ('output_tokens','Output tokens',512,HARD_LIMITS.output_tokens),
                ('max_output_tokens','Maximum output tokens per response',256,HARD_LIMITS.max_output_tokens),
                ('context_chars','Maximum prepared context characters',3000,HARD_LIMITS.context_chars),
                ('agent_turns','SDK turns per agent execution',1,500),
                ('analysis_reserve','Protected analysis model requests',0,5000),
                ('analysis_input_reserve','Protected analysis input tokens',0,20000000),
                ('analysis_output_reserve','Protected analysis output tokens',0,10000000),
                ('retries','Additional YouTube retry attempts',0,HARD_LIMITS.retries)]
        cols=st.columns(2); values={}
        for i,(field,label,lo,hi) in enumerate(fields):
            values[field]=cols[i%2].number_input(label,lo,hi,int(getattr(defaults,field)),key='aia5_limit_'+field)
        for i,(field,label,lo,hi) in enumerate([('timeout_seconds','Total investigation time (minutes)',1,1440),('analysis_time_reserve','Protected analysis time (minutes)',0,240),('model_timeout_seconds','Model request timeout (minutes)',1,30)]):
            values[field]=60*cols[i%2].number_input(label,lo,hi,int(getattr(defaults,field)/60),key='aia5_limit_'+field)
        st.caption('The initial sample and retry settings affect the loaded discussion. Reload the video if these are changed.')
        values['web_verification']=st.checkbox('Allow factual specialist to research claims on the web',value=True,key='aia5_web',help='Hosted web-search fees are separate from model token charges.')
        st.write('Model configuration')
        st.caption('Blank roles inherit AIA_MODEL from .env. Choose a stronger strategist model if available in your OpenAI account.')
        for i,role in enumerate(('strategist','manager','content','factual','patterns','individual','collective')):
            values[role+'_model']=cols[i%2].text_input(role.capitalize()+' model',key='aia5_model_'+role).strip()
        if st.checkbox('Set estimated token spending limit',key='aia5_cost'):
            values['input_price']=st.number_input('Input price (USD per million tokens)',min_value=0.0,value=0.0,step=0.01)
            values['output_price']=st.number_input('Output price (USD per million tokens)',min_value=0.0,value=0.0,step=0.01)
            values['spending_limit']=st.number_input('Maximum estimated token spending (USD)',min_value=0.01,value=10.0)
            st.caption('Disable hosted web verification for this token-only cap. Different models may have different prices; estimates use your supplied rates.')
        st.caption('Local daily counters use Pacific quota days. Configure allowances to match your actual project; provider quotas remain authoritative.')
        if Path('outputs/.aia_quota_pacific.sqlite3').exists():
            try:st.json(DailyQuota('outputs/.aia_quota_pacific.sqlite3',values['daily_search_limit'],values['daily_collection_limit']).snapshot(),expanded=False)
            except Exception:st.warning('Local daily usage unavailable.')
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
    st.caption(f'{len(bundle.comments)} discussion comments loaded · {usage["collection_requests"]} collection requests used')
    if bundle.limitations:st.caption('; '.join(bundle.limitations))
    guidance=st.text_area('What do you want to find?',placeholder='Investigate whether accounts participating in this discussion repeatedly promote the same claims across previous videos published by this channel.',max_chars=20000,height=130)
    st.subheader('Include in the investigation')
    st.caption('Optional: select accounts and comments that must be considered.')
    comments={c.key:c for c in bundle.comments}; identified={k:c for k,c in comments.items() if c.author}
    accounts={c.author.key:c.author for c in identified.values()}
    fmt_account=lambda k:accounts[k].display_name+' · '+k
    fmt_comment=lambda k:f'{comments[k].author.display_name if comments[k].author else "Unknown author"} · {comments[k].score or 0} likes · {comments[k].text[:160]}'
    selected_accounts=st.multiselect('Accounts to include',list(accounts),format_func=fmt_account,max_selections=100,key='aia5_selection_accounts')
    selected_comments=st.multiselect('Comments to include',list(identified),format_func=fmt_comment,max_selections=100,key='aia5_selection_comments',help='Only comments with stable author IDs can be used to include an account.')
    st.subheader('Exclude from the investigation')
    excluded_accounts=st.multiselect('Accounts to exclude',list(accounts),format_func=fmt_account,key='aia5_selection_ex_accounts')
    excluded_comments=st.multiselect('Comments to exclude',list(comments),format_func=fmt_comment,key='aia5_selection_ex_comments')
    st.subheader('Agent-selected accounts')
    a,b=st.columns(2)
    target=a.number_input('Target accounts',0,100,10,help='Number of agent-selected accounts to meet the strategy-defined target.')
    maximum=b.number_input('Maximum accounts to consider',0,HARD_LIMITS.maximum_candidates,20,help='Includes replacements; does not count explicitly included accounts.')
    priority=st.radio('Account selection priority',['Most likes','Relevance order'],index=1,horizontal=True)
    effort=st.selectbox('Included account investigation effort',['Standard','Extended','Maximum'],index=1,help='The strategy defines appropriate coverage and stopping criteria for the selected effort.')
    st.subheader('Investigation depth')
    profile=st.radio('Depth profile',['Quick','Balanced','Thorough'],index=1,horizontal=True).lower()
    defaults=PROFILES[profile]
    st.caption(f"Starting objective: {defaults['discussion_target']} discussions · {defaults['search_topics']} topical queries · {defaults['search_pages_per_topic']} result pages per query (when search applies).")
    objective_values={'depth_profile':profile}
    if st.checkbox('Customize investigation objectives'):
        a,b=st.columns(2)
        objective_values['discussion_target']=a.number_input('Discussion coverage target',1,5000,defaults['discussion_target'],key='coverage_'+profile)
        objective_values['search_topics']=b.number_input('Distinct topical queries to explore',1,100,defaults['search_topics'],key='topics_'+profile)
        objective_values['search_pages_per_topic']=a.number_input('Result pages per topical query',1,50,defaults['search_pages_per_topic'],key='pages_'+profile)
        if st.checkbox('Set numerical evidence floors (if applicable)'):
            objective_values['minimum_additional_comments']=a.number_input('Minimum additional comments per account',0,10000,0)
            objective_values['minimum_additional_videos']=b.number_input('Minimum additional videos per account',0,5000,0)
    st.caption('The strategist selects applicable criteria and can propose a different coverage window based on your objective. Resource limits are independent.')
    review_strategy=st.checkbox('Review strategy before follow-up collection',value=True)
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
