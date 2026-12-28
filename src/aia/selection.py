"""A stable candidate queue; explicit selections never consume automatic slots."""
from aia.errors import ConfigurationError


def candidates(original, settings):
    comments = original.comments
    by_id = {c.key:c for c in comments}
    by_id.update({c.native_id:c for c in comments})
    accounts = {c.author.key:c.author for c in comments if c.author}
    manual = {}
    for ref in settings.selected_comments:
        c = by_id.get(ref)
        if not c or not c.author:
            raise ConfigurationError('Selected comment is absent or has no stable author identifier')
        manual[c.author.key] = c.author
    for ref in settings.selected_accounts:
        a = accounts.get(ref) or accounts.get('youtube:'+ref)
        if not a:
            raise ConfigurationError('Selected account is absent from the initial sample')
        manual[a.key] = a
    ranked = sorted(comments,key=lambda c:(c.score is None,-(c.score or 0),c.rank,c.key)) if settings.ranking=='score' else sorted(comments,key=lambda c:(c.rank,c.key))
    automatic = {}
    for c in ranked:
        if c.author and c.author.key not in manual:
            automatic.setdefault(c.author.key,c.author)
    return list(manual.values()), list(automatic.values())
