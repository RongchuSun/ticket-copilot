import time
import hashlib
import json
import uuid
from pathlib import Path

from qdrant_client import QdrantClient, models
from rank_bm25 import BM25Okapi

from src.ingest.build import chunks, fingerprint
from src.llm.client import LLMClient, hashed_embedding, tokens
from src.observability.trace import collect_calls
from src.settings import ROOT, config


class Retriever:
    def __init__(self, url=None, vectors=None, embedding_client=None, fallback_reason=None,
                 path=None, semantic=False, skip_index_if_missing=False):
        self.settings = config()['retrieval']
        self.rows = chunks()
        self.embedding_client = embedding_client
        self.backend = 'semantic' if vectors is not None or semantic else ('bm25_fallback' if fallback_reason else 'offline_hash')
        self.fallback_reason = fallback_reason
        self.index_calls = []
        self.index_latency_ms = 0
        self.index_reused = False
        self.dimensions = embedding_client.dimensions if self.backend == 'semantic' else self.settings['vector_dimensions']
        self.by_id = {row['id']: row for row in self.rows}
        self.corpus_hash = fingerprint(self.rows)
        if url:
            # A configured Qdrant server always takes precedence over local storage.
            self.client = QdrantClient(url=url, timeout=20)
        elif path:
            storage_path = Path(path).expanduser()
            if not storage_path.is_absolute():
                storage_path = ROOT / storage_path
            storage_path.mkdir(parents=True, exist_ok=True)
            self.client = QdrantClient(path=str(storage_path))
        else:
            self.client = QdrantClient(':memory:')
        index_signature = json.dumps({'corpus': self.corpus_hash,
                                      'dimensions': self.dimensions, 'chunk_version': 'heading-v2',
                                      'provider': embedding_client.provider if self.backend == 'semantic' else self.backend,
                                      'endpoint_hash': hashlib.sha256(embedding_client.base.encode()).hexdigest() if self.backend == 'semantic' else None,
                                      'embedding': embedding_client.embedding_model if self.backend == 'semantic' else 'sha256-lexical-v1'}, sort_keys=True)
        self.collection = self.settings['collection'] + '_' + hashlib.sha256(index_signature.encode()).hexdigest()[:12]
        collection_exists = self.client.collection_exists(self.collection)
        if collection_exists:
            # Do not reuse a collection left incomplete by an interrupted index build.
            stored_points = self.client.count(self.collection, exact=True).count
            self.index_reused = stored_points == len(self.rows)
            if not self.index_reused:
                self.client.delete_collection(self.collection)
        if not self.index_reused and not skip_index_if_missing:
            if self.backend == 'semantic' and vectors is None:
                raise ValueError('Semantic vectors are required to build a missing collection.')
            self.client.create_collection(self.collection, vectors_config=models.VectorParams(
                size=self.dimensions, distance=models.Distance.COSINE))
            self.client.upsert(self.collection, points=[models.PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, row['id'])), vector=vectors[i] if vectors is not None else hashed_embedding(row['text']), payload=row
            ) for i, row in enumerate(self.rows)], wait=True)
        self.bm25 = BM25Okapi([tokens(row['text']) for row in self.rows])

    @classmethod
    async def create(cls, url=None, path=None, provider=None):
        llm = LLMClient(provider)
        if llm.provider == 'offline':
            return cls(url=url, path=path)
        start = time.perf_counter()
        probe = None
        with collect_calls() as calls:
            try:
                # Check the exact corpus/model signature before paying for Embeddings.
                # skip_index_if_missing keeps this probe from creating an empty collection.
                probe = cls(url=url, path=path, embedding_client=llm,
                            semantic=True, skip_index_if_missing=True)
                if probe.index_reused:
                    engine = probe
                    probe = None
                else:
                    probe.close()
                    probe = None
                    rows, vectors = chunks(), []
                    batch = config()['retrieval']['embedding_batch_size']
                    for offset in range(0, len(rows), batch):
                        embedded, _ = await llm.embeddings(
                            [r['text'] for r in rows[offset:offset + batch]], 'embedding.index')
                        vectors.extend(embedded)
                    engine = cls(url=url, path=path, vectors=vectors, embedding_client=llm)
            except Exception as exc:
                if probe is not None:
                    probe.close()
                engine = cls(url=url, path=path, embedding_client=llm,
                             fallback_reason=type(exc).__name__)
        engine.index_calls = calls
        engine.index_latency_ms = (time.perf_counter() - start) * 1000
        return engine

    async def search_async(self, query, product_id=None, mode='D'):
        status = {'backend': self.backend, 'fallback_reason': self.fallback_reason}
        if self.backend != 'semantic':
            return self.search(query, product_id, mode), status
        try:
            vectors, _ = await self.embedding_client.embeddings([query])
            return self.search(query, product_id, mode, vector=vectors[0]), status
        except Exception as exc:
            # Whole query falls back to sparse retrieval; never compare different vector spaces.
            return self.search(query, product_id, mode, sparse_only=True), {
                'backend': 'bm25_fallback', 'fallback_reason': type(exc).__name__}

    async def search_many_async(self, queries, product_id=None, mode='D'):
        if not queries:
            return [], {'backend': self.backend, 'fallback_reason': self.fallback_reason}
        status = {'backend': self.backend, 'fallback_reason': self.fallback_reason}
        if self.backend != 'semantic':
            return [self.search(q, product_id, mode) for q in queries], status
        try:
            vectors, _ = await self.embedding_client.embeddings(queries)
            return [self.search(q, product_id, mode, vector=v)
                    for q, v in zip(queries, vectors, strict=True)], status
        except Exception as exc:
            # Degrade the entire expansion batch to sparse retrieval.
            return [self.search(q, product_id, mode, sparse_only=True) for q in queries], {
                'backend': 'bm25_fallback', 'fallback_reason': type(exc).__name__}

    async def retrieve(self, query, product_id, intents, topics, mode, llm):
        from src.agent.evidence import merge_candidates
        from src.agent.evidence_plan import safe_model_text
        original, status = await self.search_async(query, product_id, mode)
        groups, queries, errors = [original], [query], []
        need_rewrite = mode == 'D' and (len(intents) > 1 or not original or
            original[0]['confidence'] < self.settings['min_confidence'] or original[0]['section'] not in topics)
        if mode == 'D' and llm.provider == 'offline':
            expanded = query
            for alias, canonical in config()['rules']['aliases'].items():
                if alias in query:
                    expanded += ' ' + canonical
            if expanded != query or need_rewrite:
                queries.append(expanded + ' ' + self.settings['second_query'])
        elif need_rewrite:
            try:
                alternatives, _ = await llm.rewrite(safe_model_text(query), intents)
                for alternative in alternatives:
                    # The original (including negation/time) remains in every expanded query.
                    if not alternative.strip() or len(alternative) > 500:
                        raise ValueError('Invalid rewrite size')
                    queries.append(query + ' 检索扩展：' + safe_model_text(alternative))
            except Exception as exc:
                errors.append('rewrite:' + type(exc).__name__)
        if len(queries) > 1:
            extras, extra_status = await self.search_many_async(queries[1:], product_id, mode)
            groups.extend(extras)
            if extra_status['backend'] == 'bm25_fallback':
                status = extra_status
        merged = merge_candidates(*groups)
        reranked = False
        if llm.provider != 'offline' and mode in ('C', 'D') and merged:
            try:
                ids, _ = await llm.rerank(safe_model_text(query), merged)
                ids += [r['id'] for r in merged if r['id'] not in ids]
                by_id = {r['id']: r for r in merged}
                merged = [by_id[i] for i in ids]
                reranked = True
            except Exception as exc:
                errors.append('rerank:' + type(exc).__name__)
        return merged, {**status, 'queries': queries, 'reranked': reranked, 'errors': errors,
                        'second_retrieval': len(queries) > 1, 'original_ranking': [r['id'] for r in original]}

    def search(self, query, product_id=None, mode='D', vector=None, sparse_only=False):
        top_k = self.settings['top_k']
        pool = self.settings['candidate_k']
        conditions = [models.FieldCondition(key='product_id', match=models.MatchValue(value=product_id))] if product_id else []
        query_filter = models.Filter(must=conditions) if conditions else None
        if self.backend == 'semantic' and vector is None and not sparse_only:
            raise ValueError('Use async search for the semantic index')
        dense = [] if sparse_only or self.backend == 'bm25_fallback' else self.client.query_points(self.collection, query=vector if vector is not None else hashed_embedding(query),
            query_filter=query_filter, limit=pool).points
        dense_scores = {p.payload['id']: float(p.score) for p in dense}
        bm_scores = self.bm25.get_scores(tokens(query))
        sparse = sorted([(row['id'], float(bm_scores[i])) for i, row in enumerate(self.rows)
                         if not product_id or row['product_id'] == product_id], key=lambda x: (-x[1], x[0]))[:pool]
        scores = dict(dense_scores)
        if mode != 'A' or not dense:
            scores = {}
            for ranked in [[(p.payload['id'], p.score) for p in dense], sparse]:
                for rank, (id_, _) in enumerate(ranked, 1):
                    scores[id_] = scores.get(id_, 0) + 1 / (self.settings['rrf_constant'] + rank)
        query_tokens = set(tokens(query))

        def overlap(id_):
            return len(query_tokens & set(tokens(self.by_id[id_]['text']))) / max(len(query_tokens), 1)

        candidates = sorted(scores, key=lambda key: (-scores[key], key))[:pool]
        if mode in ('C', 'D') and self.backend == 'offline_hash':
            for id_ in candidates:
                scores[id_] = (self.settings['rerank_overlap_weight'] * overlap(id_) +
                               self.settings['rerank_dense_weight'] * dense_scores.get(id_, 0))
        ranked = sorted(candidates, key=lambda key: (-scores[key], key))[:top_k]
        return [{**self.by_id[id_], 'score': round(scores[id_], 6),
                 'confidence': round(overlap(id_), 6)} for id_ in ranked]

    def policy(self, section):
        return {**self.by_id[f'policy#{section}'], 'score': 1.0, 'confidence': 1.0}

    def close(self):
        self.client.close()
