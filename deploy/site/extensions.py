"""Bounded process-local cache for historical aggregates only."""
from flask_caching import Cache

cache = Cache()


def init_cache(app):
    cache.init_app(app, config={'CACHE_TYPE': 'SimpleCache',
                                'CACHE_DEFAULT_TIMEOUT': 300,
                                'CACHE_THRESHOLD': 128})


def historical_report(loader, view, start, end, page):
    key = f'kc-native-v1:{view}:{start.isoformat()}:{end.isoformat()}:{page}'
    result = cache.get(key)
    if result is None:
        result = loader()
        cache.set(key, result)
    return result
