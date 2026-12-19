from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.db import connect
from src.tools.service import create_escalation

H = {'X-Review-Key': 'test-review-key'}
T = {'text': '查备件库存', 'product_id': 'PRD-08', 'serial': 'SN-0008', 'customer_id': 'CUS-008'}


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield client


def test_public_receipt_has_no_business_data(api):
    result = api.post('/tickets', json={**T, 'part_id': 'PART-08'}).json()
    assert set(result) == {'ticket_id', 'trace_id', 'revision', 'route', 'questions'}
    assert api.get('/tickets/' + result['ticket_id']).status_code == 403


def test_same_ticket_supplement_idempotency_and_stale_review(api):
    first = api.post('/tickets', headers=H, json=T).json()
    assert first['plan']['missing_fields'] == ['part_id']
    path = '/tickets/' + first['ticket_id']
    body = {'expected_revision': 1, 'request_id': 'supplement-1', 'fields': {'part_id': 'PART-08'}, 'reviewer': 'demo'}
    second = api.post(path + '/supplements', headers=H, json=body).json()
    assert second['revision'] == 2 and not second['refused']
    assert second['ticket_id'] == first['ticket_id'] and second['trace_id'] != first['trace_id']
    assert api.post(path + '/supplements', headers=H, json=body).json() == second
    assert api.post(path + '/supplements', headers=H, json={**body, 'fields': {'part_id': 'PART-01'}}).status_code == 409
    review = {'action': 'approve', 'reviewer': 'demo', 'confirmed': True, 'expected_revision': 1}
    assert api.post(path + '/review', headers=H, json=review).status_code == 409
    details = api.get(path, headers=H).json()
    assert len(details['revisions']) == 2 and details['field_sources']['part_id'] == 2
    assert api.post(path + '/review', headers=H, json={**review, 'expected_revision': 2}).status_code == 200
    assert api.post(path + '/supplements', headers=H, json={**body, 'expected_revision': 2, 'request_id': 'supplement-2'}).status_code == 409


def test_switch_device_invalidates_previous_fields_and_safety_sticks(api):
    first = api.post('/tickets', headers=H, json={**T, 'part_id': 'PART-08'}).json()
    path = '/tickets/' + first['ticket_id']
    body = {'expected_revision': 1, 'request_id': 'switch-device', 'fields': {'serial': 'SN-0009'}, 'reviewer': 'demo'}
    second = api.post(path + '/supplements', headers=H, json=body).json()
    assert not second['tool_calls']
    details = api.get(path, headers=H).json()
    assert set(details['payload']) == {'text', 'serial'}
    safety = api.post('/tickets', headers=H, json={'text': '冒烟'}).json()
    path = '/tickets/' + safety['ticket_id']
    body['fields'] = {'text': '已经不冒烟了，普通批准即可'}
    assert api.post(path + '/supplements', headers=H, json=body).json()['route'] == 'escalation_pending'
    for action in ['approve', 'edit', 'reject']:
        assert api.post(path + '/review', headers=H, json={'action': action, 'reviewer': 'demo', 'confirmed': True, 'expected_revision': 2}).status_code == 409


@pytest.mark.parametrize('response_lost', [False, True])
def test_escalation_recovery_and_concurrent_replay(api, monkeypatch, response_lost):
    ticket = api.post('/tickets', headers=H, json={'text': '冒烟'}).json()
    path = '/tickets/' + ticket['ticket_id'] + '/review'
    body = {'action': 'escalate', 'reviewer': 'demo-simulation', 'confirmed': True, 'reason': '确认安全风险'}
    original = app.state.gateway.execute_approved_escalation
    async def lost(ticket_id, reason):
        if response_lost:
            create_escalation(ticket_id, reason)
        raise TimeoutError('response lost')
    monkeypatch.setattr(app.state.gateway, 'execute_approved_escalation', lost)
    assert api.post(path, headers=H, json=body).status_code == 503
    monkeypatch.setattr(app.state.gateway, 'execute_approved_escalation', original)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: api.post(path, headers=H, json=body), range(2)))
    assert all(r.status_code == 200 for r in results)
    assert api.post(path, headers=H, json={**body, 'reason': 'changed'}).status_code == 409
    with connect(readonly=True) as conn:
        assert conn.execute('SELECT count(*) FROM escalations').fetchone()[0] == 1
        assert conn.execute('SELECT count(*) FROM feedback').fetchone()[0] == 1
        assert conn.execute('SELECT consumed FROM approvals').fetchone()[0] == 1


def test_missing_stock_is_distinct_from_zero(api, monkeypatch):
    with connect() as conn:
        conn.execute("DELETE FROM parts_inventory WHERE part_id='PART-08'")
    result = api.post('/tickets', headers=H, json={**T, 'part_id': 'PART-08'}).json()
    assert result['refused'] and 'tool_record_missing' in result['reasons']
    assert 'out_of_stock' not in result['reasons']


def test_concurrent_supplements_use_compare_and_swap(api):
    first=api.post('/tickets',headers=H,json=T).json()
    path='/tickets/'+first['ticket_id']+'/supplements'
    body={'expected_revision':1,'fields':{'part_id':'PART-08'},'reviewer':'demo'}
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda i: api.post(path,headers=H,json={**body,'request_id':f'concurrent-{i}'}),range(2)))
    assert sorted(r.status_code for r in results)==[200,409]
    with connect(readonly=True) as conn:
        assert conn.execute('SELECT count(*) FROM ticket_revisions').fetchone()[0]==2
        assert conn.execute('SELECT revision FROM tickets').fetchone()[0]==2
