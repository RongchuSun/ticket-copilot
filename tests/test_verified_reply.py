from unittest.mock import AsyncMock

from src.agent.customer_reply import customer_reply
from src.agent.graph import validate_quotes
from src.agent.verified_reply import VerifiedReplyAgent
from src.tools.client import ToolGateway


async def test_verified_paths(retrieval):
    async with ToolGateway() as gateway:
        await additional(retrieval, gateway)


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


async def additional(engine, gateway):
    """Separate from scored data. Simulate online branches without SDK requests."""
    agent = VerifiedReplyAgent(engine, gateway, provider='offline')
    ticket = dict(product_id='PRD-08', serial='SN-0008', customer_id='CUS-008', text='备件库存还有多少？')
    missing = await agent.run(ticket)
    assert missing['retrieval_status'].get('skipped_for') == 'missing_fields'
    check(missing['reasons'] == ['missing_fields'] and missing['refused']
          and missing['route'] == 'human_review' and not missing['tool_calls']
          and not missing['retrieved'] and '备件编号' in missing['draft']
          and validate_quotes(missing['quotes'], missing['evidence']), 'missing part')
    full = dict(ticket, part_id='PART-08')
    conflict = await agent.run(dict(full, serial='SN-0009'))
    assert conflict['retrieval_status'].get('skipped_for') == 'identity_mismatch'
    check(conflict['identity_check']['status'] == 'mismatch' and conflict['route'] == 'human_review'
          and not conflict['tool_calls'] and not conflict['retrieved']
          and conflict['evidence'][0]['id'] == 'policy#tools', 'mismatch')
    safe = await agent.run(full, safety_origin={'revision': 1, 'trace_id': 'demo', 'source': 'rules'}, revision=2)
    check(safe['route'] == 'escalation_pending' and not safe['tool_calls'], 'historical safety')
    broken = AsyncMock()
    broken.verify_identity.side_effect = TimeoutError
    failed = await VerifiedReplyAgent(engine, broken, provider='offline').run(full)
    check(failed['identity_check']['status'] == 'unavailable' and not failed['tool_calls']
          and not failed['retrieved'] and failed['refused'], 'preflight failure')
    broken.read.assert_not_awaited()
    changed = AsyncMock()
    changed.verify_identity.side_effect = [{'matched': True}, {'matched': False}]
    stopped = await VerifiedReplyAgent(engine, changed, provider='offline').run(full)
    check(stopped['identity_check']['status'] == 'mismatch' and stopped['refused']
          and stopped['route'] == 'human_review', 'identity changed during retrieval')
    changed.read.assert_not_awaited()
    empty = await agent.run(dict(full, product_id='PRD-03', serial='SN-0003', customer_id='CUS-003',
                                 part_id='PART-03'))
    check(empty['route'] == 'human_review' and 'out_of_stock' in empty['reasons']
          and '当前库存：0' in empty['draft'] and '无法确认发货日期' in empty['draft']
          and empty['retrieval_status'].get('reply_strategy') == 'verified_template'
          and validate_quotes(empty['quotes'], empty['evidence']), 'zero stock')
    # Exercise actual online draft branching with a mock only at the generation boundary.
    for text, kind, skip in [('查库存', 'parts', True), ('查询保修期', 'warranty', True),
                             ('设备不启动', 'fault', False), ('查保修和备件库存', 'mixed', False)]:
        agent.llm.provider = 'offline'
        state = {'ticket': dict(full, text=text)}
        for node in (agent.classify, agent.retrieve, agent.tools_node):
            state.update(await node(state))
        check(not state['refused'] and state['identity_check']['status'] == 'matched', kind)
        agent.llm.provider = 'hkust'
        agent.llm.generate = AsyncMock(side_effect=TimeoutError)
        draft = await agent.draft(state)
        if skip:
            agent.llm.generate.assert_not_awaited()
            check(draft['retrieval_status']['reply_strategy'] == 'verified_template', kind)
            state.update(draft)
            final = await agent.guardrail(state)
            check(final['draft'] == customer_reply(state, state['evidence']) and
                  validate_quotes(final['quotes'], final['evidence']), kind)
        else:
            agent.llm.generate.assert_awaited_once()
            check('llm_unavailable:TimeoutError' in draft['reasons'], kind)

        if skip:
            state['retrieval_status'] = {'backend': 'bm25_fallback'}
            state.update({'quotes': [], 'generated_clauses': []})
            await agent.draft(state)
            agent.llm.generate.assert_awaited_once()


def test_api_opt_in(monkeypatch):
    from fastapi.testclient import TestClient
    from src.api.main import app
    for flag in ('0', '1'):
        monkeypatch.setenv('COPILOT_VERIFIED_REPLY', flag)
        with TestClient(app) as client:
            health = client.get('/health').json()
            assert health['verified_reply'] == (flag == '1')
            assert health['agent_class'] == ('VerifiedReplyAgent' if flag == '1' else 'TicketAgent')
            assert isinstance(app.state.agent, VerifiedReplyAgent) == (flag == '1')
