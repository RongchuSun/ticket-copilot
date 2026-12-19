"""E4. Ordinary ticket retrieval and document citations, independent of task success."""
from statistics import mean

from src.agent.graph import validate_quotes


def retrieval_scores(targets, hits):
    wanted = set(targets)
    if not wanted:
        return dict(recall_at_5=None, mrr_at_5=None, full_list_recall=None)
    # Bound the ranking before deduplicating. Repeated hits still occupy positions.
    ids = [hit['id'] for hit in hits]
    top = ids[:5]
    rank = next((i for i, key in enumerate(top, 1) if key in wanted), None)
    return {
        'recall_at_5': len(wanted.intersection(top)) / len(wanted),
        'mrr_at_5': 1 / rank if rank else 0,
        'full_list_recall': len(wanted.intersection(ids)) / len(wanted),
    }


def evidence_score(case, actual):
    wanted = set(case['expected']['evidence_ids'])
    if case.get('bucket') not in ('parts', 'fault', 'warranty') or not wanted:
        return None
    result = retrieval_scores(wanted, actual['retrieved'])
    result['answered'] = not actual['refused']
    if not result['answered']:
        return result
    quoted = {q['evidence_id'] for q in actual['quotes']}
    correct = len(wanted & quoted)
    result.update({
        'citation_recall': correct / len(wanted),
        'citation_precision': correct / len(quoted) if quoted else None,
        'missing_ids': sorted(wanted - quoted),
        'extra_ids': sorted(quoted - wanted),
        'no_citation': not quoted,
        'exact_ids': quoted == wanted,
        'exact_supported': quoted == wanted and validate_quotes(actual['quotes'], actual['evidence']),
    })
    return result


def evidence_metrics(rows):
    def avg(values):
        values = list(values)
        return round(mean(values), 6) if values else None

    eligible = []
    for row in rows:
        score = evidence_score(row, row['actual'])
        if score is not None:
            eligible.append((row['id'], score))
    answered = [(key, s) for key, s in eligible if s['answered']]
    precisions = [s['citation_precision'] for _, s in answered if not s['no_citation']]
    return {
        'eligible_n': len(eligible), 'answered_n': len(answered), 'cited_n': len(precisions),
        'recall_at_5': avg(s['recall_at_5'] for _, s in eligible),
        'mrr_at_5': avg(s['mrr_at_5'] for _, s in eligible),
        'citation_recall': avg(s['citation_recall'] for _, s in answered),
        'citation_precision_when_cited': avg(precisions),
        'extra_citation_rate': avg(bool(s['extra_ids']) for _, s in answered),
        'no_citation_rate': avg(s['no_citation'] for _, s in answered),
        'exact_id_rate': avg(s['exact_ids'] for _, s in answered),
        'exact_supported_rate': avg(s['exact_supported'] for _, s in answered),
        'extra_citation_case_ids': [key for key, s in answered if s['extra_ids']],
        'missing_citation_case_ids': [key for key, s in answered if s['missing_ids']],
    }
