"""Local Streamlit interface. Run via `streamlit run app.py`."""
import asyncio
from pathlib import Path
import streamlit as st
from aia.config import Settings, PROFILES, configuration_notes
from aia.jobs import Worker, Journal, preview, environment
from aia.calibration import FIELDS, recommend
from aia.history import recent_observations, observation_from_json
from aia.limits import HARD_LIMITS
from aia.quota import DailyQuota, DAILY_COLLECTION_LIMIT, DAILY_SEARCH_LIMIT
from aia.reporting.writer import html_report,json_report


def objectives_form(url):
    st.subheader('Investigation objectives')
    profile=st.selectbox('Investigation profile',list(PROFILES),index=1,key='aia4_profile',
        help='Quick favors smaller scans; Balanced is the normal starting point; Thorough favors broader/deeper coverage. All allow full analytical reasoning.')
    c1,c2=st.columns(2)
    target=c1.number_input('Automatic account target',0,30,5,key='aia4_target',
        help='Number of automatically selected accounts for which you want enough evidence for analysis. Not a count of suspicious accounts.')
    manual_ceiling=c2.checkbox('Set candidate ceiling manually',key='aia4_ceiling_override',
        help='The maximum counts all automatic candidates, including replacements, but not manually selected accounts.')
    suggested_max=min(100,max(target,2*target))
    maximum=c2.number_input('Maximum automatic candidates',0,100,suggested_max,key='aia4_max_candidates') if manual_ceiling else suggested_max
    if not manual_ceiling: c2.caption(f'Automatic candidate ceiling: {maximum} (includes replacements)')
    ranking=st.selectbox('Automatic ranking',['score','rank'],format_func=lambda v:'Highest likes' if v=='score' else 'YouTube relevance order')
    scope=st.selectbox('Video discovery scope',['original channel','all channels'],index=0,key='aia4_scope',
        help='Original channel restricts follow-up videos to earlier uploads from the source channel; all channels allows wider topical search.')
    guidance=st.text_area('Investigation instructions (optional)',max_chars=2000)
    with st.expander('Evidence objectives'):
        st.caption('Minimum evidence qualifies an account for analysis. Desired evidence tells discovery when to try to collect more. Neither proves suspicious behavior.')
        a,b=st.columns(2)
        minimum_comments=a.number_input('Minimum additional comments',1,20,1)
        minimum_videos=b.number_input('Minimum additional videos',1,10,1)
        desired_comments=a.number_input('Desired additional comments',1,100,3)
        desired_videos=b.number_input('Desired additional videos',1,20,2)
    return Settings(video_url=url or 'demo',automatic_target=target,maximum_candidates=maximum,ranking=ranking,
        search_scope=scope,instructions=guidance,min_additional_comments=minimum_comments,min_additional_videos=minimum_videos,
        desired_additional_comments=desired_comments,desired_additional_videos=desired_videos),profile


def resource_override(field, recommended, container=st):
    label,low,high,help_text=FIELDS[field]
    if container.checkbox('Override '+label,key='aia4_override_'+field,help=help_text):
        return container.number_input(label,low,high,int(recommended),key='aia4_value_'+field,help=help_text)
    container.caption(f'{label}: {recommended:,} (auto)')
    return None


def preview_settings(base,profile):
    automatic=recommend(base,profile)
    overrides={}
    with st.expander('Initial discussion collection'):
        st.caption('Preview collects the original sample before selecting accounts. Changing these settings requires a new preview; other resource limits do not.')
        for field in ('initial_comments','initial_reply_requests','retries'):
            val=resource_override(field,getattr(automatic,field))
            if val is not None: overrides[field]=val
    return recommend(base,profile,overrides=overrides),overrides


def resolved_form(base,profile,bundle,usage,preview_cfg,preview_overrides,manual_count,demo):
    # Import is optional; recent completed local journals are discovered automatically.
    history=[] if demo else recent_observations()
    with st.expander('Historical calibration'):
        st.caption('Use operational statistics from comparable completed live investigations on the same channel. Comment text and account assessments do not affect budgets.')
        use_history=st.checkbox('Use previous investigations',value=True,key='aia4_use_history')
        imported=st.file_uploader('Optional: import a previous JSON report',type=['json'],key='aia4_history_import')
        if imported is not None and not demo:
            try:
                obs=observation_from_json(imported.getvalue())
                history=[obs]+[h for h in history if h!=obs]
                st.success('Report statistics loaded for this configuration.')
            except ValueError as exc: st.warning(str(exc))
        st.caption(f'{len(history)} usable live report(s) available before matching scope and depth.')
    if not use_history: history=[]
    model=None if demo else environment().get('AIA_MODEL')
    def calculate(overrides):
        return recommend(base,profile,manual_count,history,bundle.discussion.channel_id,model,overrides)
    initial=calculate({})
    # Do not silently change the sample after the user has selected accounts. The
    # preview fields are fixed for this run; the recommendation is still shown.
    overrides={k:getattr(preview_cfg,k) for k in ('initial_comments','initial_reply_requests','retries')}
    with st.expander('Advanced resource limits — optional overrides'):
        st.caption('Unchecked settings are calculated from your objectives. Checked values stay fixed when objectives or profiles change. Uncheck to return to automatic configuration.')
        cols=st.columns(2)
        for i,field in enumerate(('followup_pages','followup_reply_requests')):
            val=resource_override(field,getattr(initial,field),cols[i])
            if val is not None: overrides[field]=val
        # Use the depth overrides to recalculate dependent recommendations first.
        # A widget interaction triggers a rerun before drawing these captions.
        # Include already-active overrides so displayed automatic values match the
        # final resolution (not merely the earlier preview/depth calculation).
        known=dict(overrides)
        for field in FIELDS:
            if field not in known and st.session_state.get('aia4_override_'+field) and 'aia4_value_'+field in st.session_state:
                known[field]=st.session_state['aia4_value_'+field]
        try: interim=calculate(known)
        except ValueError: interim=calculate(overrides)  # keep controls available to correct inconsistent choices
        fields=[k for k in FIELDS if k not in (*overrides.keys(),'followup_pages','followup_reply_requests')]
        for i,field in enumerate(fields):
            val=resource_override(field,interim.configuration_trace['recommended'][field],cols[i%2])
            if val is not None: overrides[field]=val
        if not st.checkbox('Adaptively balance top-level and extra reply requests',value=True,key='aia4_adaptive_replies',
            help='Reserve most collection for broad thread scans, increase reply share when extra reply pages produce useful matches, and release unused allocation when no broad scans remain.'):
            overrides['adaptive_reply_allocation']=False
        if st.checkbox('Override starting reply budget share',key='aia4_reply_share_override'):
            overrides['reply_budget_share']=st.number_input('Initial reply share (percent)',5,80,30,key='aia4_reply_share')/100
        costs={}
        if st.checkbox('Configure estimated model costs',key='aia4_costs'):
            costs['input_price']=st.number_input('Input price per million tokens (USD)',0.,1000.,0.,format='%.4f')
            costs['output_price']=st.number_input('Output price per million tokens (USD)',0.,1000.,0.,format='%.4f')
            if st.checkbox('Enable estimated spending allowance',key='aia4_spending'):
                costs['spending_limit']=st.number_input('Estimated spending allowance (USD)',.01,1000.,1.)
    settings=calculate(overrides)
    trace=dict(settings.configuration_trace)
    trace['origins']=dict(trace['origins'])
    for k in ('initial_comments','initial_reply_requests','retries'):
        trace['origins'][k]='manual preview override' if k in preview_overrides else 'fixed by preview'
    trace['preview_collection_requests']=usage['collection_requests']
    trace['preview_elapsed_seconds']=usage.get('elapsed_seconds',0)
    trace['overrides']=sorted(set(trace['overrides'])-({'initial_comments','initial_reply_requests','retries'}-set(preview_overrides)))
    settings=Settings.model_validate({**settings.model_dump(),**costs,'configuration_trace':trace})
    st.subheader('Calculated investigation budget')
    if demo: st.caption('Offline demo; no paid API usage. Estimates describe an equivalent live plan.')
    n=trace['comparable_reports']
    st.caption(f"{'Calibrated using '+str(n)+' comparable live report(s)' if n else 'Cold-start estimates; no comparable live reports'} · {trace['planned_followup_videos']} planned follow-up videos · ~{trace['estimated_collection_requests_per_video']:.2f} collection requests/video. Estimates are not evidence guarantees.")
    metrics=st.columns(4)
    for col,label,val in zip(metrics,['Collection requests','Search requests','Model requests','Time allowance'],[f'{settings.collection_limit:,}',settings.search_limit,settings.model_requests,f'{settings.timeout_seconds/60:.1f} min']): col.metric(label,val)
    st.caption(f'Preview used {usage["collection_requests"]} collection requests; {max(0,settings.collection_limit-usage["collection_requests"]):,} remain. Up to {settings.max_videos-1} follow-up videos can be stored, and up to {settings.followup_pages*100:,} top-level threads can be scanned per video.')
    st.caption(f'At comparable scanning cost, the approved collection allowance supports roughly {trace["estimated_affordable_videos"]} follow-up videos (not a guarantee).')
    st.caption(f'Analysis protected: {settings.analysis_reserve} model requests, {settings.analysis_time_reserve/60:.1f} min, {settings.analysis_input_reserve:,} input and {settings.analysis_output_reserve:,} output tokens. Unused discovery resources remain available for analysis.')
    st.progress(settings.analysis_time_reserve/settings.timeout_seconds,text='Protected portion of overall time for analysis')
    st.caption('Objectives → search for videos → scan comment pages/replies → retain matches → analyze. Search, collection and model limits are independent; the first relevant exhausted limit can constrain a stage.')
    if initial.initial_comments>settings.initial_comments:
        st.info(f'The calculated initial sample is now {initial.initial_comments}, but the current preview has a {settings.initial_comments}-comment limit. To broaden candidate selection, increase the initial sample and preview again.')
    if trace['capped']: st.warning('Some recommendations were capped by application limits. See resolved configuration for details.')
    if n and trace['budget_limited_reports']: st.caption('Some calibration reports ended at a resource limit; estimates do not imply complete coverage or a predictable success rate.')
    ceiling_hint=trace.get('candidate_ceiling_at_observed_rate')
    if ceiling_hint and ceiling_hint>settings.maximum_candidates:
        st.caption(f'At the previously observed automatic sufficiency rate, a ceiling around {ceiling_hint} could be considered. Deeper scans may instead qualify existing accounts. Your approved ceiling is unchanged.')
    with st.expander('Application safeguards and resolved configuration'):
        st.caption('These hard ceilings cannot be raised by the calculator or per-run overrides. Provider limits and the local daily safeguard also apply.')
        st.json(HARD_LIMITS.as_dict(),expanded=False)
        if not demo:
            st.caption(f'Local daily YouTube ceilings (UTC): {DAILY_COLLECTION_LIMIT:,} collection and {DAILY_SEARCH_LIMIT} search attempts, shared by app previews and runs. These are not provider-reported remaining quota.')
            try:
                if Path('outputs/.aia_quota.sqlite3').exists(): st.json(DailyQuota('outputs/.aia_quota.sqlite3').snapshot(),expanded=False)
            except Exception: st.warning('Local daily counter is unavailable.')
        st.json(settings.model_dump(mode='json'),expanded=False)
    return settings


def show_report(r):
    st.subheader('Investigation report')
    st.write(r['stop_reason'])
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
                st.write(f"{item['origin']} · {item['additional_comments']} additional comments · {item['additional_videos']} videos")
                if item.get('assessment'):
                    st.text(item['assessment']['summary'])
                    for finding in item['assessment']['findings']:
                        st.text(finding['observation']);st.text(finding['interpretation'])
                        st.dataframe(finding['citations'],hide_index=True)
                        st.write(finding['limitations'])
                if item['errors']:
                    st.write(item['errors'])
                if 'shared_discovery' in r:
                    st.caption('Shared discovery step numbers: '+', '.join(str(i+1) for i in item['discovery']))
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
        st.subheader('Observed direct replies')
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
        if r['settings'].get('configuration_trace'):
            with st.expander('How the budget was calculated'): st.json(r['settings']['configuration_trace'])
    a,b=st.columns(2)
    a.download_button('Download JSON',json_report(r),'investigation.json','application/json')
    b.download_button('Download HTML',html_report(r),'investigation.html','text/html')


def dashboard(journal,worker=None):
    status=journal.get('status','unknown')
    st.subheader('Investigation activity')
    st.write('Status: '+status)
    if worker and status in {'created','running'} and st.button('Cancel investigation'):
        worker.cancel()
    events=journal.events(200)
    report=journal.get('report')
    usage=events[-1]['usage'] if events else (report['usage'] if report else {})
    cfg=journal.get('settings',{})
    metrics=st.columns(4)
    for c,(key,title,limit) in zip(metrics,[('search_requests','Search requests','search_limit'),('collection_requests','Collection requests','collection_limit'),('model_requests','Model requests','model_requests'),('elapsed_seconds','Elapsed seconds','timeout_seconds')]):
        c.metric(title,f"{usage.get(key,0)} / {cfg.get(limit,'—')}")
    if usage.get('phase'): st.caption('Current phase: '+usage['phase'])
    if report:
        metrics=st.columns(4)
        metrics[0].metric('Automatic sufficient',f"{report['automatic_sufficient']} / {cfg['automatic_target']}")
        metrics[1].metric('Candidates attempted',f"{report['automatic_attempted']} / {cfg['maximum_candidates']}")
        metrics[2].metric('Replacements',report['replacements'])
        metrics[3].metric('User selected with evidence',sum(x['origin']=='user' and x['status']=='sufficient' for x in report['outcomes']))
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

def main():
    st.set_page_config(page_title='AIA — Investigation workspace',layout='wide')
    st.title('Authenticity Investigation Agent')
    worker=st.session_state.get('worker')
    if worker and worker.journal.get('status') in {'created','running'}:
        live_dashboard(worker.journal,worker)
        return
    if worker and st.session_state.get('running_view'):
        st.session_state['running_view']=False
        st.session_state['switch_to_report']=True
    if st.session_state.pop('switch_to_report',False):
        st.session_state['workspace']='Current / previous investigation'
    current=st.sidebar.radio('Workspace',['New investigation','Current / previous investigation'],key='workspace')
    if current=='Current / previous investigation':
        paths=sorted(Path('outputs').glob('*/investigation.sqlite3'),key=lambda p:p.stat().st_mtime,reverse=True)
        if paths:
            path=st.selectbox('Saved investigation',paths,format_func=lambda p:p.parent.name)
            if st.button('Open saved investigation'):
                st.session_state['saved_path']=str(path)
            if st.session_state.get('saved_path'):
                saved=st.session_state['saved_path']
                dashboard(Journal(saved),worker if worker and str(worker.journal.path)==saved else None)
            elif worker:
                dashboard(worker.journal,worker)
        else:
            st.info('No saved investigations.')
        return
    demo=st.checkbox('Offline fictional demo',value=True)
    url='demo' if demo else st.text_input('YouTube video URL')
    try:
        base,profile=objectives_form(url)
        settings,preview_overrides=preview_settings(base,profile)
    except ValueError as exc:
        st.error(str(exc));return
    signature=(demo,url,settings.initial_comments,settings.initial_reply_requests,settings.retries)
    if st.button('Preview discussion',disabled=not url):
        try:
            with st.spinner('Loading initial sample...'):
                bundle,usage=asyncio.run(preview(settings,demo))
            st.session_state['preview']=(signature,bundle,usage)
        except Exception as exc:
            from aia.errors import AIAError
            st.error(str(exc) if isinstance(exc,AIAError) else f'Preview failed ({type(exc).__name__})')
    saved=st.session_state.get('preview')
    if not saved or saved[0]!=signature:
        st.info('Preview the discussion before selecting comments and starting.')
        return
    _,bundle,usage=saved
    st.subheader('Original discussion')
    st.text(bundle.discussion.title)
    st.caption(f'{len(bundle.comments)} sampled comments; {usage["collection_requests"]} collection requests used in preview.')
    if bundle.limitations:
        st.caption('; '.join(bundle.limitations))
    comments={c.key:c for c in bundle.comments if c.author}
    selected=st.multiselect('Optional comments to investigate',list(comments),format_func=lambda k:f'{comments[k].author.display_name} · {comments[k].score or 0} likes · {comments[k].text[:140]}',max_selections=50,key='select_'+bundle.discussion.native_id)
    accounts={c.author.key:c.author for c in comments.values()}
    account_selection=st.multiselect('Optional accounts from initial sample',list(accounts),format_func=lambda k:accounts[k].display_name+' · '+k,max_selections=50,key='accounts_'+bundle.discussion.native_id)
    manual_count=len(set(account_selection)|{comments[k].author.key for k in selected})
    base=Settings.model_validate({**base.model_dump(),'selected_comments':tuple(selected),'selected_accounts':tuple(account_selection)})
    try:
        settings=resolved_form(base,profile,bundle,usage,settings,preview_overrides,manual_count,demo)
    except ValueError as exc:
        st.error(str(exc));return
    for note in configuration_notes(settings): st.warning(note)
    budget_too_low=usage['collection_requests']>=settings.collection_limit or usage['search_requests']>settings.search_limit
    if budget_too_low: st.error('Approved collection budget must leave room beyond the already-used preview requests.')
    if st.button('Start investigation',type='primary',disabled=budget_too_low or not (settings.automatic_target or selected or account_selection)):
        try:
            worker=Worker(settings,demo,bundle,usage)
            st.session_state['worker']=worker
            st.session_state['running_view']=True
            st.session_state['saved_path']=str(worker.journal.path)
            worker.start()
            st.rerun()
        except Exception as exc:
            from aia.errors import AIAError
            st.error(str(exc) if isinstance(exc,AIAError) else f'Could not start investigation ({type(exc).__name__})')
    if worker and worker.journal.get('report'):
        st.caption('The last report is available in Current / previous investigation.')
