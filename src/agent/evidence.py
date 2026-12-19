"""Relevance is separate from verbatim fidelity and ranking confidence."""


def audit_candidates(rows, ticket, topics, by_id):
    accepted, audit = [], []
    for rank, row in enumerate(rows, 1):
        canonical = by_id.get(row['id'])
        reason = None
        if not canonical or canonical['text'] != row['text']:
            reason = 'unknown_or_modified_evidence'
        elif row.get('version') != canonical.get('version') or not canonical.get('active', True):
            reason = 'inactive_or_stale_version'
        elif row.get('product_id') != ticket.get('product_id'):
            reason = 'wrong_product'
        elif row.get('section') not in topics:
            reason = 'unrelated_topic'
        audit.append({'id': row['id'], 'rank': rank, 'accepted': reason is None,
                      'reason': reason or 'product_topic_version_match', 'score': row.get('score'),
                      'confidence_signal': row.get('confidence')})
        if not reason:
            accepted.append(row)
    # At least one valid source for each requested topic, regardless of lexical score.
    selected = []
    for topic in topics:
        match = next((row for row in accepted if row['section'] == topic), None)
        if match:
            selected.append(match)
    missing = [t for t in topics if not any(r['section'] == t for r in selected)]
    return selected, audit, missing


def merge_candidates(*groups):
    merged = {}
    for query_index, rows in enumerate(groups):
        for rank, row in enumerate(rows, 1):
            if row['id'] not in merged:
                merged[row['id']] = {**row, 'retrieval_ranks': []}
            merged[row['id']]['retrieval_ranks'].append({'query': query_index, 'rank': rank})
    return list(merged.values())
