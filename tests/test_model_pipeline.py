import asyncio
import json

import httpx
import pytest

from src.llm.client import LLMClient
from src.observability.trace import collect_calls, aggregate_usage


def mock_client(monkeypatch, handler):
    monkeypatch.setenv('HKUST_API_KEY', 'test-only')
    monkeypatch.setenv('HKUST_MODEL', 'test-chat')
    monkeypatch.setenv('HKUST_EMBEDDING_MODEL', 'test-vector')
    monkeypatch.setenv('EMBEDDING_DIMENSIONS', '3')
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kw: original(transport=httpx.MockTransport(handler), **kw))
    return LLMClient('hkust')


@pytest.mark.parametrize('vectors', [ [[1, 0]], [[0, 0, 0]], [[1, 0, float('nan')]] ])
async def test_invalid_embeddings_fail_closed(monkeypatch, vectors):
    def handler(req):
        return httpx.Response(200, content=json.dumps({'data': [{'index': i, 'embedding': v} for i,v in enumerate(vectors)]}).encode())
    client = mock_client(monkeypatch, handler)
    with collect_calls() as calls:
        with pytest.raises(ValueError):
            await client.embeddings(['test'])
    assert calls[0]['status'] == 'invalid_output'


async def test_hkust_header_usage_and_request_isolation(monkeypatch):
    def handler(req):
        assert req.headers['api-key'] == 'test-only'
        assert 'authorization' not in req.headers
        return httpx.Response(200, json={'choices': [{'message': {'content': '{"intents":["warranty"],"topics":["warranty"],"confidence":0.9}'}}],
                                        'usage': {'prompt_tokens': 12, 'completion_tokens': 8}})
    client = mock_client(monkeypatch, handler)
    async def run():
        with collect_calls() as calls:
            await client.understand('保修')
            return aggregate_usage(calls,'hkust'), calls
    results = await asyncio.gather(run(), run())
    assert all(r[0]['calls'] == 1 and r[0]['input_tokens'] == 12 for r in results)
    assert 'test-only' not in json.dumps(results)


async def test_illegal_intent_and_ranking_ids(monkeypatch):
    def handler(req):
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"ids":["foreign"]}'}}]})
    client = mock_client(monkeypatch,handler)
    with pytest.raises(ValueError):
        await client.understand('保修')
    with pytest.raises(ValueError):
        await client.rerank('保修',[{'id':'a','text':'保修'}])


async def test_generated_number_and_foreign_citation_rejected(monkeypatch):
    def handler(req):
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"clauses":[{"evidence_id":"a","text":"库存100件"}]}'}}]})
    client = mock_client(monkeypatch,handler)
    with pytest.raises(ValueError):
        await client.generate(['parts'],[{'id':'a','text':'库存由系统查询'}])


async def test_semantic_index_and_query_share_space(monkeypatch):
    from src.retrieval.engine import Retriever
    def handler(req):
        payload = json.loads(req.content)
        return httpx.Response(200,json={'data':[{'index':i,'embedding':[1.,.2,.3]} for i in range(len(payload['input']))],
                                       'usage':{'prompt_tokens':10}})
    mock_client(monkeypatch,handler)
    first = await Retriever.create(provider='hkust')
    assert first.backend == 'semantic' and first.dimensions == 3
    rows,status = await first.search_async('保修','PRD-01')
    assert rows and all(r['product_id']=='PRD-01' for r in rows)
    assert status['backend']=='semantic'
    monkeypatch.setenv('HKUST_EMBEDDING_MODEL','different-model')
    second = await Retriever.create(provider='hkust')
    assert second.collection != first.collection
    first.close()
    second.close()


async def test_embedding_outage_sparse_fallback_is_explicit(monkeypatch):
    from src.retrieval.engine import Retriever
    def handler(req):
        return httpx.Response(401,json={'error':'denied'})
    mock_client(monkeypatch,handler)
    engine = await Retriever.create(provider='hkust')
    try:
        rows,status = await engine.search_async('保修','PRD-01')
        assert rows and status['backend']=='bm25_fallback'
        assert engine.index_calls[0]['status']=='failed'
    finally:
        engine.close()


@pytest.mark.parametrize('batch_fails', [False, True])
async def test_expanded_queries_use_one_embedding_batch(monkeypatch, batch_fails):
    from src.agent.evidence import merge_candidates
    from src.retrieval.engine import Retriever

    requests = []
    query = '备件库存'
    alternatives = ['仓库发货情况', '库存查询', '备件供应']
    expanded = [query + ' 检索扩展：' + item for item in alternatives]

    def handler(req):
        payload = json.loads(req.content)
        texts = payload['input']
        requests.append(texts)
        if batch_fails and texts == expanded:
            return httpx.Response(401, json={'error': 'denied'})
        return httpx.Response(200, json={
            'data': [{'index': i, 'embedding': [1., 0., 0.]} for i in range(len(texts))],
            'usage': {'prompt_tokens': 10},
        })

    llm = mock_client(monkeypatch, handler)
    engine = await Retriever.create(provider='hkust')

    async def rewrite(question, intents):
        return alternatives, {}

    async def rerank(question, rows):
        return [row['id'] for row in rows], {}

    monkeypatch.setattr(llm, 'rewrite', rewrite)
    monkeypatch.setattr(llm, 'rerank', rerank)
    try:
        assert engine.backend == 'semantic'
        requests.clear()
        original = engine.search(query, 'PRD-08', 'D', vector=[1., 0., 0.])
        expected = merge_candidates(original, *[
            engine.search(q, 'PRD-08', 'D', vector=[1., 0., 0.], sparse_only=batch_fails)
            for q in expanded
        ])
        with collect_calls() as calls:
            rows, status = await engine.retrieve(query, 'PRD-08', ['parts', 'warranty'],
                                                 ['parts', 'warranty'], 'D', llm)
        assert requests == [[query], expanded]
        assert len(calls) == 2
        assert rows == expected
        assert status['queries'] == [query, *expanded]
        assert status['second_retrieval'] and status['reranked']
        assert status['backend'] == ('bm25_fallback' if batch_fails else 'semantic')
        assert bool(status['fallback_reason']) == batch_fails
    finally:
        engine.close()

async def test_persistent_semantic_index_is_reused_without_reembedding(tmp_path, monkeypatch):
    from src.retrieval.engine import Retriever

    requests = []

    def handler(req):
        payload = json.loads(req.content)
        inputs = payload['input']
        requests.append(inputs)
        return httpx.Response(200, json={
            'data': [{'index': i, 'embedding': [1., 0., 0.]} for i in range(len(inputs))],
            'usage': {'prompt_tokens': 10},
        })

    mock_client(monkeypatch, handler)
    storage_path = str(tmp_path / 'qdrant')

    first = await Retriever.create(provider='hkust', path=storage_path)
    try:
        assert first.backend == 'semantic'
        assert first.index_reused is False
        assert first.index_calls
        collection = first.collection
    finally:
        first.close()

    requests.clear()
    second = await Retriever.create(provider='hkust', path=storage_path)
    try:
        assert second.backend == 'semantic'
        assert second.index_reused is True
        assert second.collection == collection
        assert second.index_calls == []
        assert requests == []
    finally:
        second.close()


async def test_grounding_rejection_is_reported_separately(monkeypatch):
    from src.llm.client import GroundingRejectedError

    responses = [
        {'choices': [{'message': {'content': json.dumps({
            'clauses': [{'evidence_id': 'PRD-01#parts', 'text': '请以本型号配套备件为准。'}]
        }, ensure_ascii=False)}}]},
        {'choices': [{'message': {'content': '{"supported":false}'}}]},
    ]

    def handler(req):
        body = responses.pop(0)
        return httpx.Response(200, json=body)

    client = mock_client(monkeypatch, handler)
    evidence = [{'id': 'PRD-01#parts', 'text': '本产品配套备件以产品手册为准。'}]
    with collect_calls() as calls:
        with pytest.raises(GroundingRejectedError):
            await client.generate(['parts'], evidence)

    assert [call['stage'] for call in calls] == ['generation', 'grounding_check']
    assert calls[0]['status'] == 'success'
    assert calls[1]['status'] == 'success'
    assert calls[1]['grounding_decision'] == {
        'accepted': False,
        'supported': False,
        'field_present': True,
        'value_type': 'bool',
    }
