import json

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.db import connect
from src.tools.client import ToolGateway
from src.tools.service import create_escalation, get_warranty

HEADERS = {'X-Review-Key': 'test-review-key'}
INPUT = {'text': '不启动', 'product_id': 'PRD-01', 'serial': 'SN-0001', 'customer_id': 'CUS-001'}


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield client


def test_health_and_business_tools(api):
    assert api.get('/health').json()['status'] == 'ok'
    response = api.post('/tickets', headers=HEADERS, json=INPUT)
    assert response.status_code == 201
    result = response.json()
    assert result['route'] == 'auto_draft'
    assert len(result['tool_calls']) == 2
    assert all(c['ok'] for c in result['tool_calls'])
    assert '[tool:get_warranty]' in result['draft']
    assert api.get('/tickets').status_code == 403
    ticket = api.get('/tickets/' + result['ticket_id'], headers=HEADERS).json()
    assert ticket['audit'][0]['trace_id'] == result['trace_id']


def test_approval_required_and_idempotent(api):
    result = api.post('/tickets', headers=HEADERS, json={'text': '外壳漏电', 'product_id': 'PRD-01'}).json()
    ticket_id = result['ticket_id']
    with pytest.raises(PermissionError):
        create_escalation(ticket_id, '安全风险')
    review = {'action': 'escalate', 'reviewer': 'tester', 'confirmed': True, 'reason': '安全风险'}
    path = f'/tickets/{ticket_id}/review'
    assert api.post(path, json=review).status_code == 403
    assert api.post(path, headers=HEADERS, json={**review, 'confirmed': False}).status_code == 422
    assert api.post(path, headers=HEADERS, json={**review, 'action': 'approve'}).status_code == 409
    first = api.post(path, headers=HEADERS, json=review)
    assert first.status_code == 200, first.text
    second = api.post(path, headers=HEADERS, json=review)
    assert second.status_code == 200
    assert first.json()['escalation']['id'] == second.json()['escalation']['id']
    with connect(readonly=True) as conn:
        assert conn.execute('SELECT count(*) FROM escalations').fetchone()[0] == 1
        assert conn.execute('SELECT count(*) FROM feedback').fetchone()[0] == 1
        assert conn.execute('SELECT consumed FROM approvals').fetchone()[0] == 1
    with pytest.raises(PermissionError):
        create_escalation(ticket_id, '换个原因')


def test_edit_feedback_and_audit(api):
    result = api.post('/tickets', headers=HEADERS, json=INPUT).json()
    path = f"/tickets/{result['ticket_id']}/review"
    body = {'action': 'edit', 'reviewer': 'tester', 'confirmed': True, 'edited_draft': '没有引用'}
    assert api.post(path, headers=HEADERS, json=body).status_code == 422
    body['edited_draft'] = result['draft'] + '\n请确认机身型号。'
    assert api.post(path, headers=HEADERS, json=body).json()['status'] == 'edited'
    details = api.get(f"/tickets/{result['ticket_id']}", headers=HEADERS).json()
    assert details['feedback'][0]['edited_draft'] == body['edited_draft']
    assert details['audit'][-1]['action'] == 'human_edit'


def test_bad_identity_and_stock(api):
    mismatch = api.post('/tickets', headers=HEADERS, json={**INPUT, 'serial': 'SN-0002'}).json()
    assert mismatch['refused'] and 'identity_mismatch' in mismatch['reasons']
    assert mismatch['tool_calls'] == []
    assert mismatch['identity_check'] == {'status': 'mismatch'}
    assert '人工核验' in mismatch['draft']
    stock = api.post('/tickets', headers=HEADERS, json={'text': '备件库存', 'product_id': 'PRD-03', 'serial': 'SN-0003',
                                     'customer_id': 'CUS-003', 'part_id': 'PART-03'}).json()
    assert stock['route'] == 'human_review' and 'out_of_stock' in stock['reasons']
    assert '当前库存：0' in stock['draft']


def test_warranty_expiry_boundary(monkeypatch):
    monkeypatch.setenv('BUSINESS_DATE', '2027-12-31')
    assert get_warranty('SN-0001')['active']
    monkeypatch.setenv('BUSINESS_DATE', '2028-01-01')
    assert not get_warranty('SN-0001')['active']
    assert not get_warranty("' OR 1=1 --")['found']


async def test_real_mcp_transport_and_unapproved_write():
    async with ToolGateway() as gateway:
        result = await gateway.read('get_warranty', {'serial': 'SN-0001'})
        assert result['active'] and result['product_id'] == 'PRD-01'
        with pytest.raises(RuntimeError):
            await gateway.execute_approved_escalation('no-ticket', 'unsafe')


def test_data_reproducibility(tmp_path, monkeypatch):
    import shutil
    from data import generate as generator
    from src.settings import ROOT
    (tmp_path / 'data/manuals').mkdir(parents=True)
    shutil.copy2(ROOT / 'data/manuals/policy.md', tmp_path / 'data/manuals/policy.md')
    monkeypatch.setattr(generator, 'ROOT', tmp_path)
    generator.generate()
    before = (tmp_path / 'data/manifest.json').read_bytes()
    generator.generate()
    assert before == (tmp_path / 'data/manifest.json').read_bytes()
    assert len(json.loads((tmp_path / 'eval/golden.json').read_text())) >= 120


def test_retrieval_product_isolation(retrieval):
    for mode in ['A', 'B', 'C', 'D']:
        hits = retrieval.search('不启动 检查电源', 'PRD-01', mode)
        assert hits and all(h['product_id'] == 'PRD-01' for h in hits)
        assert 'PRD-01#start' in {h['id'] for h in hits}
