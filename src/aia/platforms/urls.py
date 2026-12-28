"""Strict YouTube video URL parsing; input URLs are never fetched."""
import re
from urllib.parse import parse_qs, urlsplit
from aia.errors import ConfigurationError
from aia.models import Platform, validate_source_url


def video_id(url: str) -> str:
    try:
        validate_source_url(url, Platform.YOUTUBE)
        p = urlsplit(url)
        if p.hostname == 'youtu.be':
            value = p.path.strip('/')
        elif p.path == '/watch':
            values = parse_qs(p.query).get('v', [])
            value = values[0] if len(values) == 1 else ''
        elif re.fullmatch(r'/(shorts|live)/[A-Za-z0-9_-]{11}/?', p.path):
            value = p.path.split('/')[2]
        else:
            value = ''
        if re.fullmatch(r'[A-Za-z0-9_-]{11}', value):
            return value
    except ValueError:
        pass
    raise ConfigurationError('Enter a valid HTTPS YouTube video URL')


def canonical_url(identifier: str) -> str:
    if not re.fullmatch(r'[A-Za-z0-9_-]{11}', identifier):
        raise ConfigurationError('Invalid YouTube video identifier')
    return f'https://www.youtube.com/watch?v={identifier}'
