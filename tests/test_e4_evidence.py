from eval.evidence_metrics import evidence_metrics, evidence_score, retrieval_scores
from eval.runner import metrics, score


def example(quoted, refused=False, bucket='parts'):
    case = {'bucket': bucket, 'id': 'sample',
            'expected': {'category': bucket, 'priority': 'P2', 'refused': False,
                         'tool_calls': [], 'evidence_ids': ['A']}}
    actual = {'category': bucket, 'priority': 'P2', 'refused': refused, 'tool_calls': [],
              'route': 'auto_draft', 'usage': {'estimated_usd': 0}, 'latency_ms': 1,
              'retrieved': [{'id': 'A'}], 'evidence': [{'id': k, 'text': k} for k in 'AB'],
              'quotes': [{'evidence_id': k, 'quote': k} for k in quoted]}
    return score(case, actual)


def test_fifth_included_sixth_excluded_before_deduplication():
    hits = [{'id': k} for k in 'XXXXAB']
    assert retrieval_scores(['A'], hits)['mrr_at_5'] == 0.2
    assert retrieval_scores(['B'], hits) == dict(recall_at_5=0, mrr_at_5=0, full_list_recall=1)
    assert retrieval_scores(['A', 'B'], hits)['recall_at_5'] == 0.5
    assert retrieval_scores([], hits)['recall_at_5'] is None


def test_extra_citation_does_not_change_legacy_result():
    row = example('AAB')
    assert row['target_citation_ok'] and row['task_ok_e2']
    assert row['e4']['extra_ids'] == ['B']
    assert row['e4']['citation_precision'] == 0.5
    assert not row['e4']['exact_supported']
    assert metrics([row])['e4']['extra_citation_rate'] == 1


def test_exact_id_does_not_establish_verbatim_support():
    row = example('A')
    assert row['e4']['exact_supported']
    row['actual']['quotes'][0]['quote'] = 'altered'
    result = evidence_score(row, row['actual'])
    assert result['exact_ids'] and not result['exact_supported']


def test_no_citation_is_a_miss_without_precision_denominator():
    m = evidence_metrics([example(''), example('A')])
    assert m['cited_n'] == 1 and m['answered_n'] == 2
    assert m['citation_precision_when_cited'] == 1
    assert m['no_citation_rate'] == m['citation_recall'] == 0.5


def test_refusal_and_policy_routes_have_different_denominators():
    row = example('B', refused=True)
    row['actual']['retrieved'] = []
    m = evidence_metrics([row, example('A', bucket='safety')])
    assert m['eligible_n'] == 1 and m['answered_n'] == 0
    assert m['recall_at_5'] == 0
    assert m['exact_supported_rate'] is None
    assert evidence_metrics([])['recall_at_5'] is None
