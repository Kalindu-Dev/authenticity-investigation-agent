"""Local Streamlit interface. Run via `streamlit run app.py`."""
import asyncio
from pathlib import Path
import streamlit as st
from aia.config import Settings, PROFILES, configuration_notes
from aia.jobs import Worker, Journal, preview
from aia.reporting.writer import html_report,json_report


def settings_form(url):
    st.subheader('Investigation settings')
    profile=st.selectbox('Investigation profile',list(PROFILES),index=1,key='aia31_profile',help='Profiles set YouTube scan and time budgets. OpenAI analysis allowances remain generous in every profile.')
    defaults=Settings(video_url=url or 'demo',**PROFILES[profile])
    c1,c2,c3=st.columns(3)
    target=c1.number_input('Automatic account target',0,30,defaults.automatic_target)
    maximum=c2.number_input('Maximum automatic candidates',0,100,max(target,defaults.maximum_candidates))
    timeout=c3.number_input('Time allowance (seconds)',10,14400,defaults.timeout_seconds,key='aia31_timeout_'+profile)
    ranking=st.selectbox('Automatic ranking',['score','rank'],format_func=lambda v:'Highest likes' if v=='score' else 'YouTube relevance order')
    guidance=st.text_area('Investigation instructions (optional)',max_chars=2000)
    scope=st.selectbox('Video discovery scope',['original channel','all channels'],index=0,key='aia31_scope',help='Original channel restricts searches and uploads to the source channel and earlier videos. All channels allows wider topical search.')
    values={'search_scope':scope,'automatic_target':target,'maximum_candidates':maximum,'timeout_seconds':timeout,'ranking':ranking,'instructions':guidance}
    with st.expander('Advanced resource limits'):
        names={
            'initial_comments':('Initial comment sample',1,1000),'initial_reply_requests':('Initial extra reply requests',0,50),
            'followup_pages':('Maximum top-level pages per related video',1,200),'scan_batch_pages':('Top-level pages per scan visit',1,50),'followup_reply_requests':('Extra reply requests per related video',0,100),
            'search_limit':('Search requests',0,100),'collection_limit':('Collection requests',1,2000),
            'searches_per_candidate':('Searches per shared pass',1,12),'candidate_collection_requests':('Collection requests per shared pass',1,500),'videos_per_candidate':('Distinct videos per shared pass',1,50),
            'discovery_rounds':('Discovery rounds per shared pass',1,10),'search_results':('Results per search',1,50),
            'min_additional_comments':('Minimum additional comments',1,20),'min_additional_videos':('Minimum additional videos',1,10),
            'desired_additional_comments':('Desired additional comments',1,100),'desired_additional_videos':('Desired additional videos',1,20),
            'max_evidence':('Maximum stored evidence',500,30000),'max_videos':('Maximum sampled videos',1,200),
            'model_requests':('Model requests',1,500),'analysis_reserve':('Model requests reserved for analysis',0,100),
            'input_tokens':('Input token allowance',5000,10000000),'output_tokens':('Output token allowance',512,1000000),
            'max_output_tokens':('Maximum output tokens per model call',256,64000),'context_chars':('Context character allowance per model call',3000,1000000),'model_timeout_seconds':('Model request timeout (seconds)',30,600),
            'retries':('API retries',0,2)}
        cols=st.columns(2)
        for i,(field,(label,low,high)) in enumerate(names.items()):
            values[field]=cols[i%2].number_input(label,low,high,getattr(defaults,field),key='aia31_cfg_'+profile+'_'+field)
        if st.checkbox('Configure estimated model costs'):
            values['input_price']=st.number_input('Input price per million tokens (USD)',0.0,1000.0,0.0,format='%.4f')
            values['output_price']=st.number_input('Output price per million tokens (USD)',0.0,1000.0,0.0,format='%.4f')
            if st.checkbox('Enable estimated spending allowance'):
                values['spending_limit']=st.number_input('Estimated spending allowance (USD)',0.01,1000.0,1.0)
        st.caption('Up to 100 top-level threads per page, plus embedded replies. The scan limit is separate from retained evidence. Token/spending checks are estimates, not provider billing guarantees.')
    return Settings(video_url=url or 'demo',**values)


def show_report(r):
    st.subheader('Investigation report')
    st.write(r['stop_reason'])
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
                       'Top-level pages':x.get('top_level_pages'),'Reply requests':x.get('reply_pages'),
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
        settings=settings_form(url)
    except ValueError as exc:
        st.error(str(exc));return
    signature=(demo,url,settings.initial_comments,settings.initial_reply_requests,settings.collection_limit,settings.retries)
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
    settings=settings.model_copy(update={'selected_comments':tuple(selected),'selected_accounts':tuple(account_selection)})
    settings=Settings.model_validate(settings.model_dump())
    for note in configuration_notes(settings):
        st.warning(note)
    with st.expander('Resolved configuration'):
        st.json(settings.model_dump(mode='json'))
    if st.button('Start investigation',type='primary',disabled=not (settings.automatic_target or selected or account_selection)):
        worker=Worker(settings,demo,bundle,usage)
        st.session_state['worker']=worker
        st.session_state['running_view']=True
        st.session_state['saved_path']=str(worker.journal.path)
        worker.start()
        st.rerun()
    if worker and worker.journal.get('report'):
        st.caption('The last report is available in Current / previous investigation.')
