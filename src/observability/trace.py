from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import os
import re
import threading
import unicodedata
from pathlib import Path

from src.settings import ROOT

_lock = threading.Lock()


def sanitize(text, normalize=True):
    if normalize:
        text = unicodedata.normalize('NFKC', text)
    text = ''.join(c for c in text if unicodedata.category(c) != 'Cf')
    text = re.sub(r'(?<!\d)1[3-9]\d{9}(?!\d)', '[PHONE]', text)
    text = re.sub(r'[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}', '[EMAIL]', text)
    text = re.sub(r'(?<!\d)\d{17}[\dXx](?!\d)', '[ID]', text)
    text = re.sub(r'(?i)Bearer\s+[a-z0-9._~+/=-]+', 'Bearer [REDACTED]', text)
    text = re.sub(r'\bsk-[a-zA-Z0-9_-]{12,}', '[REDACTED]', text)
    return text.strip()


def input_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def write_trace(trace):
    path = Path(os.getenv('TRACE_PATH', str(ROOT / 'runtime/traces.jsonl')))
    path.parent.mkdir(parents=True, exist_ok=True)
    # Generic traces keep tool status/timing; business identifiers/history stay in protected SQLite.
    trace = dict(trace)
    trace['tool_calls'] = [{k: c[k] for k in ('name', 'ok', 'error', 'latency_ms') if k in c}
                           for c in trace.get('tool_calls', [])]
    with _lock, path.open('a') as f:
        f.write(json.dumps(trace, ensure_ascii=False) + '\n')


# Context-local accounting avoids cross-request leakage during concurrent API calls.

_model_calls = ContextVar('ticket_model_calls', default=None)


@contextmanager
def collect_calls():
    calls = []
    token = _model_calls.set(calls)
    try:
        yield calls
    finally:
        _model_calls.reset(token)


def record_call(call):
    calls = _model_calls.get()
    if calls is not None:
        calls.append(call)


def aggregate_usage(calls, provider):
    def total(key):
        return sum(c[key] for c in calls) if all(c.get(key) is not None for c in calls) else None
    return {'provider': provider, 'calls': len(calls),
            'errors': sum(c['status'] != 'success' for c in calls),
            'input_tokens': total('input_tokens'), 'output_tokens': total('output_tokens'),
            'estimated_usd': total('estimated_usd'),
            'usage_reported_calls': sum(c.get('input_tokens') is not None for c in calls)}
