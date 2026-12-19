import pytest

from src.agent.graph import TicketAgent
from src.llm.client import GroundingRejectedError


@pytest.mark.parametrize('qty', [0, 7])
async def test_rejected_generation_uses_verified_stock_only(qty):
    agent = TicketAgent(None, None, provider='hkust')

    async def reject(*_):
        raise GroundingRejectedError('rejected')

    agent.llm.generate = reject
    row = dict(id='P-X#parts', product_id='P-X', section='parts', active=True,
               text='对应标准备件为 SP-X。库存为零时不得承诺发货日期，请人工安排补货。')
    state = dict(plan={'intents': ['parts']}, category='parts', evidence=[row],
                 reasons=['out_of_stock'] if qty == 0 else [], injection=False, refused=False,
                 identity_check={'status': 'matched'}, tool_calls=[
                     dict(name='get_warranty', ok=True, result=dict(
                         found=True, active=True, part_id='SP-X', expires_on='2030-01-01', as_of='2029-01-01')),
                     dict(name='check_stock', ok=True, result=dict(
                         found=True, part_id='SP-X', quantity=qty, checked_at='2029-01-01T00:00:00Z'))])
    state.update(await agent.draft(state))
    result = await agent.guardrail(state)
    assert result['route'] == 'human_review'
    assert result['reasons'] == (['out_of_stock'] if qty == 0 else []) + ['grounding_rejected']
    assert state['generated_clauses'] == []
    assert result['quotes'][0]['quote'] == row['text']
    draft = result['draft']
    assert f'当前库存：{qty} 件' in draft and '[tool:check_stock]' in draft and '[P-X#parts]' in draft
    assert '保修' not in draft and 'get_warranty' not in draft and '请人工安排补货' not in draft
    expected = '暂时无法确认发货日期' if qty == 0 else '不代表预留或发货承诺'
    assert expected in draft
