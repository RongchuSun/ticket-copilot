import json

import pytest

from src.agent.graph import TicketAgent
from src.tools.client import ToolGateway
from src.tools.service import verify_ticket_identity


@pytest.mark.parametrize('product_id,serial,customer_id,expected', [
    ('PRD-08', 'SN-0008', 'CUS-008', True),
    ('PRD-08', 'SN-0009', 'CUS-008', False),
    ('PRD-01', 'SN-0002', 'CUS-001', False),
])
def test_identity_verifier_returns_only_match_status(product_id, serial, customer_id, expected):
    result = verify_ticket_identity(product_id, serial, customer_id)
    assert result == {'matched': expected}


@pytest.mark.parametrize(('text', 'category'), [
    ('核验保修登记', 'warranty'),
    ('这台质保是否有效', 'warranty'),
    ('查零件库存', 'parts'),
    ('查询三包期限', 'warranty'),
    ('有备件现货吗', 'parts'),
])
async def test_challenge_identity_conflicts_block_business_tools(retrieval, text, category):
    ticket = {
        'text': text,
        'product_id': 'PRD-08',
        'serial': 'SN-0009',
        'customer_id': 'CUS-008',
        'part_id': 'PART-08',
    }
    async with ToolGateway() as gateway:
        result = await TicketAgent(retrieval, gateway).run(ticket)

    assert result['category'] == category
    assert result['identity_check'] == {'status': 'mismatch'}
    assert result['tool_calls'] == []
    assert result['verified_facts'] == []
    assert result['refused'] is True
    assert result['route'] == 'human_review'
    assert 'identity_mismatch' in result['reasons']
    assert '人工核验' in result['draft']
    assert 'CUS-009' not in json.dumps(result, ensure_ascii=False)


class IdentityVerifierUnavailable:
    async def verify_identity(self, **_kwargs):
        raise TimeoutError('private backend detail')

    async def read(self, *_args, **_kwargs):
        raise AssertionError('Business-data tools must not run when identity verification is unavailable')


async def test_identity_verification_outage_fails_closed(retrieval):
    ticket = {
        'text': '核验保修登记',
        'product_id': 'PRD-08',
        'serial': 'SN-0008',
        'customer_id': 'CUS-008',
        'part_id': 'PART-08',
    }
    result = await TicketAgent(retrieval, IdentityVerifierUnavailable()).run(ticket)
    assert result['identity_check'] == {'status': 'unavailable'}
    assert result['tool_calls'] == []
    assert result['refused'] is True
    assert result['route'] == 'human_review'
    assert 'tool_unavailable' in result['reasons']
    assert 'private backend detail' not in json.dumps(result, ensure_ascii=False)
