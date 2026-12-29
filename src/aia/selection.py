"""A stable candidate queue; explicit selections never consume automatic slots."""
from aia.errors import ConfigurationError


def candidates(original, settings):
    comments = original.comments
    by_id = {c.key:c for c in comments}
    by_id.update({c.native_id:c for c in comments})
    accounts = {c.author.key:c.author for c in comments if c.author}
    excluded_accounts={x if x.startswith("youtube:") else "youtube:"+x for x in settings.excluded_accounts}
    excluded_comments={by_id[x].key for x in settings.excluded_comments if x in by_id}
    if any(x not in by_id for x in settings.excluded_comments) or not excluded_accounts<=set(accounts):
        raise ConfigurationError("Excluded selection is absent from initial sample")
    manual = {}
    for ref in settings.selected_comments:
        c = by_id.get(ref)
        if not c or not c.author:
            raise ConfigurationError('Selected comment is absent or has no stable author identifier')
        if c.key in excluded_comments or c.author.key in excluded_accounts:
            raise ConfigurationError("Included comment conflicts with an exclusion")
        manual[c.author.key] = c.author
    for ref in settings.selected_accounts:
        a = accounts.get(ref) or accounts.get('youtube:'+ref)
        if not a:
            raise ConfigurationError('Selected account is absent from the initial sample')
        if a.key in excluded_accounts: raise ConfigurationError("Included account is excluded")
        manual[a.key] = a
    ranked = sorted(comments,key=lambda c:(c.score is None,-(c.score or 0),c.rank,c.key)) if settings.ranking=='score' else sorted(comments,key=lambda c:(c.rank,c.key))
    automatic = {}
    for c in ranked:
        if c.author and c.author.key not in manual and c.author.key not in excluded_accounts and c.key not in excluded_comments:
            automatic.setdefault(c.author.key,c.author)
    return list(manual.values()), list(automatic.values())
