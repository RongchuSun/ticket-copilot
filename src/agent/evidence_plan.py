"""Deterministic evidence requirements; model outputs never confer permissions."""
import re

from src.settings import config


def ordinary_intents(text):
    return [name for name, terms in config()['rules']['categories'].items() if any(t in text for t in terms)]


def topics_for(text, intents):
    topics = [i for i in intents if i in ('warranty', 'parts')]
    if 'fault' in intents:
        topics += [topic for topic, terms in config()['evidence']['fault_topics'].items()
                   if any(t in text for t in terms)]
    return list(dict.fromkeys(topics))


def make_plan(ticket, intents, topics, mode='D'):
    required = ['product_id'] if intents else []
    if mode == 'D' and intents:
        required += ['serial', 'customer_id']
        if 'parts' in intents:
            required.append('part_id')
    missing = [f for f in required if not ticket.get(f)]
    if not intents:
        missing = ['description']
    return {'intents': intents, 'topics': topics, 'required_fields': required, 'missing_fields': missing,
            'questions': [config()['evidence']['questions'][f] for f in missing],
            'identity_scope': 'synthetic_record_match_only',
            'tools_eligible': mode == 'D' and bool(intents) and not missing}


def safe_model_text(text):
    # IDs remain structured/local. Never ask a model to establish customer identity.
    return re.sub(r'\b(?:PRD-\d+|PART-\d+|SN-\d+|CUS-\d+)\b', '[ENTITY]', text, flags=re.ASCII)
