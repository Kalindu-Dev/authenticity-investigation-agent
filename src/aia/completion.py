"""Task completion contracts. Coverage objectives are not API allowances."""
from typing import Literal
from pydantic import Field, model_validator
from aia.models import Record

PROFILES = {
    'quick': {'discussion_target': 15, 'search_topics': 3, 'search_pages_per_topic': 1, 'expansion_increment': 15, 'maximum_coverage': 100, 'minimum_additional_comments': 15, 'minimum_additional_videos': 5},
    'balanced': {'discussion_target': 50, 'search_topics': 6, 'search_pages_per_topic': 2, 'expansion_increment': 25, 'maximum_coverage': 300, 'minimum_additional_comments': 50, 'minimum_additional_videos': 20},
    'thorough': {'discussion_target': 100, 'search_topics': 10, 'search_pages_per_topic': 3, 'expansion_increment': 50, 'maximum_coverage': 750, 'minimum_additional_comments': 100, 'minimum_additional_videos': 40},
}


def objective_defaults(settings):
    result = dict(PROFILES[settings.depth_profile])
    for name in result:
        value = getattr(settings, name)
        if value is not None:
            result[name] = value
    result['maximum_coverage']=max(result['discussion_target'],result['maximum_coverage'])
    result['reserve_candidates']=settings.reserve_candidates
    return result


class CompletionContract(Record):
    mode: Literal['fixed_coverage', 'evidence_or_coverage', 'original_only']
    discussion_target: int = Field(ge=0, le=5000)
    search_topics: int = Field(ge=0, le=100)
    search_pages_per_topic: int = Field(ge=0, le=50)
    minimum_additional_comments: int = Field(ge=0, le=10000)
    minimum_additional_videos: int = Field(ge=0, le=5000)
    full_coverage: bool
    expansion_increment: int = Field(default=0, ge=0, le=5000)
    maximum_coverage: int | None = Field(default=None, ge=0, le=5000)
    reserve_candidates: int = Field(default=0, ge=0, le=100)

    @model_validator(mode='after')
    def compatible(self):
        if self.mode == 'original_only':
            if self.discussion_target or self.minimum_additional_comments or self.minimum_additional_videos or self.search_topics or self.search_pages_per_topic:
                raise ValueError('Original-only strategy cannot require additional discussions or comments')
        elif not self.discussion_target:
            raise ValueError('Follow-up investigation requires a positive coverage target')
        if bool(self.search_topics)!=bool(self.search_pages_per_topic):
            raise ValueError('Search topics and pages must both be positive or both zero')
        maximum = self.maximum_coverage if self.maximum_coverage is not None else self.discussion_target
        if maximum < self.discussion_target:
            raise ValueError('Maximum coverage cannot be below initial coverage')
        if self.mode != 'evidence_or_coverage' and (maximum != self.discussion_target or self.expansion_increment):
            raise ValueError('Expansion requires evidence-driven coverage')
        if maximum > self.discussion_target and not self.expansion_increment:
            raise ValueError('Expansion requires a positive increment')
        if self.minimum_additional_videos > maximum:
            raise ValueError('Additional-video evidence floor exceeds discussion coverage objective')
        return self


def build_contract(settings, plan):
    """Honor explicit user overrides. Strategist chooses applicability and scope.

    Legacy scripted strategies without completion fields use their upload window,
    or profile defaults for other methods. No budgets are derived here.
    """
    defaults = objective_defaults(settings)
    original = plan.initial_method == 'original_only'
    mode = settings.completion_mode or plan.completion_mode or ('original_only' if original else
        'fixed_coverage' if plan.initial_method == 'uploads' and plan.full_coverage else 'evidence_or_coverage')
    if original != (mode == 'original_only'):
        raise ValueError('Completion mode conflicts with the initial method')
    if original and any(m != 'original_only' for m in plan.methods):
        raise ValueError('Original-only completion cannot include follow-up methods')
    target = (settings.discussion_target if settings.discussion_target is not None else
              plan.discussion_target if plan.discussion_target is not None else
              plan.initial_upload_count if plan.initial_method == 'uploads' else defaults['discussion_target'])
    # Included-account effort is a shared finite window, not separate API budgets.
    if not original and settings.discussion_target is None:
        target = max(target, plan.included_coverage_target)
    comments = settings.minimum_additional_comments if settings.minimum_additional_comments is not None else plan.minimum_additional_comments
    videos = settings.minimum_additional_videos if settings.minimum_additional_videos is not None else plan.minimum_additional_videos
    if original and (comments or videos):
        raise ValueError('Requested additional evidence is incompatible with original-only discovery')
    if original:
        target = 0
        comments=videos=0
    else:
        comments=defaults['minimum_additional_comments'] if comments is None else comments
        videos=defaults['minimum_additional_videos'] if videos is None else videos
        if not comments and not videos:
            # A follow-up objective must have some follow-up evidence to justify a model call.
            comments=1

    maximum=target
    increment=0
    if mode=='evidence_or_coverage':
        maximum=settings.maximum_coverage if settings.maximum_coverage is not None else plan.maximum_coverage if plan.maximum_coverage is not None else max(target,defaults['maximum_coverage'])
        increment=settings.expansion_increment or plan.expansion_increment or defaults['expansion_increment']
    reserves=0 if original or not settings.automatic_target else min(max(0,settings.maximum_candidates-settings.automatic_target),settings.reserve_candidates if plan.reserve_candidates is None else min(settings.reserve_candidates,plan.reserve_candidates))
    return CompletionContract(mode=mode, discussion_target=target, maximum_coverage=maximum, expansion_increment=increment,reserve_candidates=reserves,
        search_topics=defaults['search_topics'] if 'search' in plan.methods else 0,
        search_pages_per_topic=defaults['search_pages_per_topic'] if 'search' in plan.methods else 0,
        minimum_additional_comments=comments, minimum_additional_videos=videos,
        full_coverage=plan.full_coverage)


def ratio(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def tuning_metrics(report):
    """Denominators are explicit; no historical auto-tuning or assumed ground truth."""
    u, s = report['usage'], report['settings']
    d = report['discovery_summary']
    outcomes = report['outcomes']
    scans = d['scanned_videos']
    requests = u['collection_requests']
    examined = d['followup_examined']
    matches = d['followup_matching_comments']
    followup_requests = max(0, requests - report.get('initial_collection_requests', 0))
    pairs = {'collection_requests':'collection_limit','search_requests':'search_limit',
             'model_requests':'model_requests','input_tokens':'input_tokens','output_tokens':'output_tokens',
             'elapsed_seconds':'timeout_seconds'}
    p=report['completion_progress']; c=report.get('completion_contract') or {}
    full=sum(bool(x['complete']) for x in report['coverage'] if 'examined' in x)
    return {
        'source':report['source'],
        'objective_utilization': {
            'discussion_coverage':{'target':p['discussion_target'],'attempted_to_terminal':len(p['terminal_video_ids']),'examined':len(p['examined_video_ids']),'complete':len(p['complete_video_ids']),'terminal_fraction':ratio(len(p['terminal_video_ids']),p['discussion_target']),'complete_fraction':ratio(len(p['complete_video_ids']),p['discussion_target'])},
            'topical_exploration':{'topics_attempted':p['search_topics_attempted'],'topics_target':p['search_topics_target'],'topic_fraction':ratio(p['search_topics_attempted'],p['search_topics_target']),'page_counts':p['search_pages_by_topic'],'pages_per_topic_target':p['search_pages_per_topic']},
            'candidate_ceiling':{'attempted':report['automatic_attempted'],'maximum':s['maximum_candidates'],'fraction':ratio(report['automatic_attempted'],s['maximum_candidates'])},
            'evidence_floors':{'minimum_additional_comments':c.get('minimum_additional_comments'),'minimum_additional_videos':c.get('minimum_additional_videos'),'accounts_meeting_floors':sum(o.get('evidence_floor_met',False) for o in outcomes),'accounts_considered':len(outcomes)}},
        'coverage_constraints':{'videos_at_top_page_cap_with_more_threads':sum(not x.get('top_level_exhausted',False) and x.get('top_level_pages',0)>=s['followup_pages'] for x in report['coverage'] if 'examined' in x),'videos_at_reply_cap_with_missing_replies':sum(bool(x.get('unexamined_replies_in_seen_threads',0)) and x.get('reply_pages',0)>=s['followup_reply_requests'] for x in report['coverage'] if 'examined' in x),'failed_video_count':len(d['failed_video_ids']),'excluded_video_count':len(d['excluded_video_ids'])},
        'resource_utilization': {k: {'used':u[k], 'allowance':s[v], 'fraction':ratio(u[k],s[v])} for k,v in pairs.items()},
        'initial_collection_requests': report.get('initial_collection_requests',0),
        'followup_collection_requests':followup_requests,
        'collection_requests_per_scanned_video':ratio(followup_requests,scans),
        'comments_examined_per_followup_request':ratio(examined,followup_requests),
        'matching_comments_per_followup_request':ratio(matches,followup_requests),
        'matching_fraction_of_examined':ratio(matches,examined),
        'automatic_target_fraction':ratio(report['agent_selected_target_met'],s['automatic_target']),
        'automatic_qualification_fraction':ratio(report['agent_selected_target_met'],report['automatic_attempted']),
        'included_target_fraction':ratio(sum(o['target_met'] for o in outcomes if o['origin']=='user'),sum(o['origin']=='user' for o in outcomes)),
        'complete_followup_videos':full,
        'complete_fraction_of_scanned':ratio(full,scans),
        'followup_scanned_videos':scans,
        'specialist_reviews':sum(len(o['specialist_reviews']) for o in outcomes),
        'model_requests_per_assessed_account':ratio(u['model_requests'],sum(o.get('analysis_status')=='complete' for o in outcomes)),
        'unknown_model_requests':u['unknown_model_requests'],
    }
