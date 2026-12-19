"""Structured supplements are authoritative fields; free text cannot overwrite IDs."""
from src.observability.trace import sanitize

IDENTITY = ('product_id', 'serial', 'customer_id', 'part_id')


def merge_supplement(previous, patch, sources, revision):
    merged, origins = dict(previous), dict(sources)
    # Switching device or customer invalidates every related identity field unless explicitly reconfirmed.
    switched = any(k in patch and patch[k] != previous.get(k) for k in IDENTITY[:3])
    if switched:
        for key in IDENTITY:
            merged.pop(key, None)
            origins.pop(key, None)
    for key, value in patch.items():
        if key == 'text':
            # Retain original safety/injection signals; a supplement cannot erase the initial report.
            merged['text'] = sanitize(previous['text'] + '\n补充：' + value)
        elif value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
        origins[key] = revision
    return merged, origins
