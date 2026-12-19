import json

import httpx
import pytest

from src.agent.graph import TicketAgent, validate_quotes
from src.llm.client import LLMClient


class BrokenTools:
    async def read(self, *args):
        raise TimeoutError('Sensitive server exception must not appear in trace')


async def test_tool_outage_forces_review(retrieval):
    result = await TicketAgent(retrieval, BrokenTools()).run(
        {'text': '查保修', 'product_id': 'PRD-01', 'serial': 'SN-0001', 'customer_id': 'CUS-001'})
    assert result['route'] == 'human_review' and result['refused']
    assert 'tool_unavailable' in result['reasons']
    assert 'Sensitive' not in json.dumps(result)


async def test_llm_outage_forces_review(retrieval):
    agent = TicketAgent(retrieval, BrokenTools(), mode='C', provider='local')
    async def understand(_):
        return {'intents': ['fault'], 'topics': ['start'], 'confidence': .9}, {}
    agent.llm.understand = understand
    async def timeout(*_):
        raise httpx.ReadTimeout('private response')
    agent.llm.generate = timeout
    result = await agent.run({'text': '不启动', 'product_id': 'PRD-01'})
    assert result['refused'] and result['route'] == 'human_review'
    assert 'private response' not in result['draft']


def test_malformed_quote_is_rejected():
    assert not validate_quotes([{'evidence_id': [], 'quote': {}}], [{'id': 'a', 'text': 'b'}])


async def test_openai_compatible_adapter(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'unit-test-not-real')
    monkeypatch.setenv('OPENAI_MODEL', 'test-model')
    monkeypatch.setenv('INPUT_USD_PER_MILLION', '1')
    monkeypatch.setenv('OUTPUT_USD_PER_MILLION', '2')
    seen = []
    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={'choices': [{'message': {'content': '{"quotes":[]}'}}],
                                          'usage': {'prompt_tokens': 100, 'completion_tokens': 10}})
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs))
    response, usage = await LLMClient('openai').draft([{'id': 'test', 'text': 'source'}])
    assert response == {'quotes': []}
    assert usage['estimated_usd'] == pytest.approx(.00012)
    assert seen[0]['model'] == 'test-model'
    assert 'tools' not in seen[0]
