import pytest

from src.agent.customer_reply import customer_reply


def sample(quantity):
    state = dict(category='parts', refused=False, plan={'intents': ['parts']},
                 reasons=['out_of_stock'] if quantity == 0 else [],
                 tool_calls=[
                     dict(name='get_warranty', ok=True, result=dict(
                         found=True, active=True, as_of='2030-03-02', expires_on='2030-03-02')),
                     dict(name='check_stock', ok=True, result=dict(
                         found=True, part_id='SP-X', quantity=quantity))])
    return state, [dict(id='P-X#parts', product_id='P-X', section='parts', text='标准备件为 SP-X。')]


@pytest.mark.parametrize('qty', [0, 1, 37])
def test_inventory_customer_scope(qty):
    state, rows = sample(qty)
    reply = customer_reply(state, rows)
    assert f'当前库存：{qty} 件' in reply
    assert '[P-X#parts]' in reply and '[tool:check_stock]' in reply
    assert '保修' not in reply and 'get_warranty' not in reply
    assert ('补货' in reply) == (qty == 0)
    assert ('库存不代表预留或发货承诺' in reply) == (qty > 0)


def test_combined_intents_and_warranty_only():
    state, rows = sample(3)
    rows.append(dict(section='warranty', id='P-X#warranty', text='截止当日仍有效，需人工核验损坏原因和凭证。'))
    state['plan']['intents'].append('warranty')
    reply = customer_reply(state, rows)
    assert '2030-03-02' in reply and '[tool:get_warranty]' in reply and '[tool:check_stock]' in reply
    state['plan']['intents'] = ['warranty']
    state['category'] = 'warranty'
    state['tool_calls'][0]['result'].update(active=False, as_of='2030-03-03')
    reply = customer_reply(state, rows[1:])
    assert '已过保修期' in reply and '库存' not in reply and '人工核验' in reply


@pytest.mark.parametrize('reason', ['grounding_rejected', 'mandatory_limit_omitted',
                                    'llm_unavailable:ConnectTimeout', 'tool_unavailable'])
def test_do_not_replace_failures(reason):
    state, rows = sample(7)
    state['reasons'] = [reason]
    assert customer_reply(state, rows) is None


def test_missing_record_and_safety_do_not_render_stock():
    state, rows = sample(7)
    state['tool_calls'][-1]['result']['found'] = False
    assert customer_reply(state, rows) is None
    state, rows = sample(7)
    state['category'] = 'safety'
    assert customer_reply(state, rows) is None


def test_missing_and_mismatch_replies():
    state, rows = sample(7)
    state.update(refused=True, reasons=['missing_fields'], tool_calls=[])
    state['plan']['missing_fields'] = ['part_id']
    assert '备件编号' in customer_reply(state, rows)
    state['reasons'] = ['identity_mismatch']
    reply = customer_reply(state, [{'id': 'policy#tools'}])
    assert '人工核验' in reply and 'SP-X' not in reply
