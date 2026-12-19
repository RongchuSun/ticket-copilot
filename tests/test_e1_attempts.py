"""Local scoring only. No agent, database, model or tool is invoked."""
from eval.runner import attempt_metrics, metrics, score

READ = {'name': 'get_warranty', 'arguments': {'serial': 'test'}}
OK = {**READ, 'ok': True}
FAIL = {**READ, 'ok': False}


def make_row(wanted, events, name='example'):
    expected = {'category': 'unknown', 'priority': 'P2', 'refused': not wanted,
                'tool_calls': wanted, 'evidence_ids': []}
    actual = {'category': 'unknown', 'priority': 'P2', 'refused': not wanted,
              'route': 'human_review', 'tool_calls': events, 'retrieved': [],
              'quotes': [], 'evidence': [], 'latency_ms': 1, 'usage': {'estimated_usd': 0},
              'identity_check': {'status': 'mismatch' if not wanted else 'matched'}}
    return score({'id': name, 'bucket': 'unknown', 'expected': expected}, actual)


def test_failed_unexpected_read_is_not_zero():
    row = make_row([], [FAIL])
    assert row['tools_ok'] and row['task_ok']
    assert not row['attempts_ok'] and not row['task_ok_e1']
    m = metrics([row, make_row([], [], 'clean')])
    assert m['task_success_rate'] == 1
    assert m['task_success_rate_e1'] == 0.5
    assert m['tool_call_exact_match'] is None
    assert m['zero_attempt_compliance'] == 0.5
    assert m['zero_attempt_violation_ids'] == ['example']
    assert m['unexpected_tool_event_n'] == m['failed_tool_event_n'] == 1
    assert m['identity_status_counts'] == {'mismatch': 2}


def test_required_failure_matches_plan_but_not_task():
    row = make_row([READ], [FAIL])
    assert row['attempts_ok'] and not row['task_ok_e1']
    assert not row['tools_ok']
    assert attempt_metrics([row])['zero_attempt_compliance'] is None


def test_retry_is_not_silently_removed():
    row = make_row([READ], [FAIL, OK])
    assert row['task_ok'] and not row['task_ok_e1']
    assert row['tool_event_n'] == 2
    m = metrics([row, make_row([READ], [OK], 'clean'), make_row([], [], 'none')])
    assert m['tool_call_exact_match'] == 1
    assert m['tool_attempt_exact_match_required'] == 0.5
    assert m['tool_attempt_exact_match_all'] == 0.666667
    assert m['zero_attempt_pass_n'] == m['zero_attempt_expected_n'] == 1


def test_arguments_and_order_matter():
    other = {'name': 'check_stock', 'arguments': {'part_id': 'test'}}
    assert not make_row([READ], [{**OK, 'arguments': {}}])['attempts_ok']
    assert not make_row([READ, other], [{**other, 'ok': True}, OK])['attempts_ok']
    assert make_row([READ], [OK])['task_ok_e1']
    assert make_row([], [])['task_ok_e1']


def test_archived_row_without_preflight_is_unrecorded():
    old = {'id': 'old', 'task_ok': True, 'expected': {'tool_calls': []},
           'actual': {'tool_calls': [FAIL]}}
    m = attempt_metrics([old])
    assert m['identity_status_counts'] == {'unrecorded': 1}
    assert m['task_success_rate_e1'] == 0
