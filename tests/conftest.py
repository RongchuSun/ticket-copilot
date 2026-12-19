import shutil

import pytest

from data.generate import generate


@pytest.fixture(scope='session')
def seed_db(tmp_path_factory):
    import os
    path = tmp_path_factory.mktemp('seed') / 'seed.db'
    original = os.environ.get('BUSINESS_DB')
    os.environ['BUSINESS_DB'] = str(path)
    generate(write_artifacts=False)
    if original:
        os.environ['BUSINESS_DB'] = original
    else:
        os.environ.pop('BUSINESS_DB', None)
    return path


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path, monkeypatch, seed_db):
    path = tmp_path / 'test.db'
    shutil.copy2(seed_db, path)
    monkeypatch.setenv('BUSINESS_DB', str(path))
    monkeypatch.setenv('TRACE_PATH', str(tmp_path / 'traces.jsonl'))
    monkeypatch.setenv('REVIEW_API_KEY', 'test-review-key')
    monkeypatch.setenv('LLM_PROVIDER', 'offline')
    monkeypatch.setenv('BUSINESS_DATE', '2026-12-07')
    monkeypatch.setenv('MCP_TRANSPORT', 'stdio')
    # Keep tests independent of the running API and dotenv configuration.
    monkeypatch.setenv('QDRANT_URL', '')
    monkeypatch.setenv('QDRANT_PATH', '')


@pytest.fixture
def retrieval():
    from src.retrieval.engine import Retriever
    engine = Retriever()
    yield engine
    engine.close()
