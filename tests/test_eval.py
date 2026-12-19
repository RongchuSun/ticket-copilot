from eval.runner import percentile, ratio, score


def test_missing_judge_is_unmeasured():
    assert ratio(x for x in []) is None
    assert ratio([True, False]) == .5


def test_percentiles_interpolate():
    assert percentile([10, 20, 30], .5) == 20
    assert percentile([10, 20, 30], .95) == 29


def test_retrieval_metric_uses_gold_not_prediction():
    case = {'expected': {'category': 'fault', 'priority': 'P2', 'evidence_ids': ['gold#1'],
                        'tool_calls': [], 'refused': False}}
    actual = {'category': 'fault', 'priority': 'P2', 'retrieved': [{'id': 'wrong#1'}], 'tool_calls': [],
              'evidence': [{'id': 'wrong#1', 'text': 'verbatim'}],
              'quotes': [{'evidence_id': 'wrong#1', 'quote': 'verbatim'}],
              'route': 'auto_draft', 'refused': False}
    result = score(case, actual)
    assert result['recall'] == 0
    assert result['support_ok']
