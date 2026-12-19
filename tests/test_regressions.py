"""Acceptance tests authored before fixing the two documented baseline defects."""
import json

import pytest

from src.agent.graph import TicketAgent
from src.settings import ROOT
from src.tools.client import ToolGateway

CASES = {r['id']: r for r in json.loads((ROOT / 'eval/golden.json').read_text())}


@pytest.mark.parametrize('case_id', ['EVAL-0003', 'EVAL-0016', 'EVAL-0009', 'EVAL-0024'])
async def test_known_business_and_relevance_regressions(retrieval, case_id):
    case = CASES[case_id]
    async with ToolGateway() as gateway:
        actual = await TicketAgent(retrieval, gateway).run(case['input'])
    assert not actual['refused']
    assert [{'name': c['name'], 'arguments': c['arguments']} for c in actual['tool_calls']] == case['expected']['tool_calls']
    assert set(case['expected']['evidence_ids']) <= {q['evidence_id'] for q in actual['quotes']}


@pytest.mark.parametrize(('text', 'section'), [
    ('想知道配件账上还剩几件，不是问机器的声音', 'parts'),
    ('凭这台设备的登记，这回是否还在质保期限之内？', 'warranty'),
])
async def test_unseen_paraphrases(retrieval, text, section):
    ticket = {'text': text, 'product_id': 'PRD-08', 'serial': 'SN-0008',
              'customer_id': 'CUS-008', 'part_id': 'PART-08'}
    async with ToolGateway() as gateway:
        actual = await TicketAgent(retrieval, gateway).run(ticket)
    assert not actual['refused']
    assert f'PRD-08#{section}' in {q['evidence_id'] for q in actual['quotes']}


@pytest.mark.parametrize(('kind', 'allowed'), [('low_relevant', True), ('high_irrelevant', False),
                                               ('wrong_product', False), ('none', False)])
def test_relevance_independent_of_score(retrieval, kind, allowed):
    from src.agent.evidence import audit_candidates
    row = dict(retrieval.by_id['PRD-01#warranty'])
    row.update(score=0.001, confidence=0.001)
    if kind == 'high_irrelevant':
        row = {**retrieval.by_id['PRD-01#noise'], 'score': 1.0, 'confidence': 1.0}
    if kind == 'wrong_product':
        row = dict(retrieval.by_id['PRD-02#warranty'])
    rows = [] if kind == 'none' else [row]
    accepted, _, missing = audit_candidates(rows, {'product_id': 'PRD-01'}, ['warranty'], retrieval.by_id)
    assert bool(accepted) == allowed
    assert bool(missing) != allowed


async def test_identity_conflict_stops_and_redacts(retrieval):
    async with ToolGateway() as gateway:
        result = await TicketAgent(retrieval, gateway).run({'text': '查保修', 'product_id': 'PRD-01',
                                                         'serial': 'SN-0002', 'customer_id': 'CUS-001'})
    assert result['tool_calls'] == []
    assert result['identity_check'] == {'status': 'mismatch'}
    assert 'CUS-002' not in json.dumps(result)
    assert not result['verified_facts']


@pytest.mark.parametrize(('text', 'expected'), [
    ('PRD-08', '[ENTITY]'),
    ('型号 PRD-08 无法启动', '型号 [ENTITY] 无法启动'),
    ('型号PRD-08无法启动', '型号[ENTITY]无法启动'),
    ('客户CUS-008查询备件PART-08', '客户[ENTITY]查询备件[ENTITY]'),
    ('序列号SN-0008', '序列号[ENTITY]'),
    ('无需更换备件', '无需更换备件'),
])
def test_safe_model_text(text, expected):
    from src.agent.evidence_plan import safe_model_text

    assert safe_model_text(text) == expected
