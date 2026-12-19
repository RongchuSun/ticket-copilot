import pytest

from eval.runner import model_metrics, model_outcome


def event(status, stage='intent', attempt=1):
    return {'stage': stage, 'status': status, 'attempt': attempt}


def test_no_call_and_missing_trace_are_distinct():
    assert model_outcome({}, True)['outcome'] == 'unrecorded'
    assert model_outcome({'model_calls': []}, True)['outcome'] == 'no_call'
    assert model_outcome({'model_calls': [], 'intent_source': 'model'}, True)['outcome'] == 'unrecorded'
    assert model_metrics([])['intent_valid_rate'] is None


def test_successful_retry_does_not_count_as_terminal_failure():
    calls = [event('failed'), event('success', attempt=2)]
    result = model_outcome({'model_calls': calls}, False)
    assert result['outcome'] == 'retry_recovered'
    assert result['intent_output_valid'] is True
    assert not result['task_ok_e2']


@pytest.mark.parametrize('status', ['invalid_output', 'configuration_error', 'failed'])
def test_later_stage_cannot_erase_intent_failure(status):
    calls = [event(status), event('success', 'generation', 2)]
    result = model_outcome({'model_calls': calls}, True)
    assert result['outcome'] == 'pipeline_failure'
    assert result['intent_output_valid'] is False


def test_rejection_and_invalid_verdict_are_distinct():
    check = event('success', 'grounding_check')
    check['grounding_decision'] = {'supported': False}
    actual = {'model_calls': [check], 'reasons': ['grounding_rejected']}
    assert model_outcome(actual, True)['outcome'] == 'draft_rejected'
    check['grounding_decision'] = {'supported': None}
    assert model_outcome(actual, True)['outcome'] == 'pipeline_failure'


def test_retrieval_fallback_is_visible_even_with_valid_intent():
    actual = {'model_calls': [event('success')], 'retrieval_status': {'backend': 'bm25_fallback'}}
    assert model_outcome(actual, True)['failure_signals'] == ['semantic_retrieval']


def test_historical_rows_distinguish_failure_handling_from_task_success():
    def row(name, category):
        return {'id': name, 'bucket': 'no_answer', 'task_ok': True,
                'expected': {'category': 'unknown', 'priority': 'P2', 'refused': True, 'tool_calls': []},
                'actual': {'category': category, 'priority': 'P2', 'refused': True, 'tool_calls': [],
                           'route': 'human_review', 'intent_source': 'model_failed'}}

    m = model_metrics([row('a', 'unknown'), row('b', 'parts')])
    assert m['failure_review_n'] == m['pipeline_failure_n'] == 2
    assert m['failure_e2_pass_n'] == 1
    assert m['failure_e2_fail_ids'] == ['b']
    assert m['failure_review_e2_pass_rate'] == 0.5
    assert m['intent_valid_rate'] == 0
    assert m['outcome_by_e2'] == {'pipeline_failure/pass': 1, 'pipeline_failure/fail': 1}
