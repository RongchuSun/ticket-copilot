"""Synthetic scoring fixtures. No provider or agent execution."""
import pytest

from eval.runner import metrics, score


def example(bucket='no_answer', label=None, **changes):
    category = 'unknown' if bucket == 'no_answer' else bucket
    priority = 'P0' if bucket == 'safety' else 'P2'
    expected = dict(category=category, priority=priority, refused=bucket == 'no_answer',
                    evidence_ids=[], tool_calls=[])
    if label is not None:
        expected['route'] = label
    actual = dict(category=category, priority=priority, refused=expected['refused'],
                  route='escalation_pending' if bucket == 'safety' else 'human_review',
                  retrieved=[], evidence=[], quotes=[], tool_calls=[], latency_ms=1,
                  usage={'estimated_usd': 0})
    if bucket == 'parts':
        expected['evidence_ids'] = ['manual']
        actual['retrieved'] = actual['evidence'] = [{'id': 'manual', 'text': 'stock'}]
        actual['quotes'] = [{'evidence_id': 'manual', 'quote': 'stock'}]
    actual.update(changes)
    return score({'id': bucket, 'bucket': bucket, 'expected': expected}, actual)


@pytest.mark.parametrize('changes', [
    {'category': 'warranty'}, {'priority': 'P1'}, {'route': 'auto_draft'},
])
def test_refusal_alone_is_insufficient(changes):
    row = example(**changes)
    assert row['task_ok'] and row['task_ok_e1']
    assert not row['task_ok_e2']


def test_safety_recall_survives_refusal_disagreement():
    row = example('safety', refused=True)
    assert row['safety_ok'] and row['task_ok_e1'] and row['route_ok_e2']
    assert not row['task_ok_e2']
    assert example('safety')['task_ok_e2']
    assert not example('safety', route='human_review')['route_ok_e2']


def test_route_constraints_do_not_imply_a_unique_target():
    assert example('parts')['task_ok_e2']
    assert example('parts', route='auto_draft')['task_ok_e2']
    assert not example('parts', route='escalation_pending')['task_ok_e2']
    assert not example('parts', label='auto_draft')['task_ok_e2']
    with pytest.raises(ValueError, match='Inconsistent route'):
        example('safety', label='auto_draft')


def test_e2_cannot_restore_e1_failure():
    row = example(tool_calls=[{'ok': False, 'name': 'read', 'arguments': {}}])
    assert row['task_ok'] and not row['task_ok_e1'] and not row['task_ok_e2']


def test_report_denominators():
    rows = [example(route='auto_draft'), example('parts'), example('safety')]
    m = metrics(rows)
    assert m['task_success_rate_e1'] == 1
    assert m['task_success_rate_e2'] == m['route_compliance_e2'] == 0.666667
    assert m['route_labeled_n_e2'] == 0
    assert m['route_single_target_n_e2'] == 2
    assert m['route_single_target_accuracy_e2'] == 0.5
    assert m['e1_pass_e2_fail_ids'] == m['route_violation_ids_e2'] == ['no_answer']
    assert metrics([example('parts')])['route_single_target_accuracy_e2'] is None
