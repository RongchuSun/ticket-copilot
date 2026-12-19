from src.ingest import build
from src.retrieval.engine import Retriever


def test_shortened_manual_removes_stale_sections(tmp_path, monkeypatch):
    path=tmp_path/'data/manuals'
    path.mkdir(parents=True)
    manual=path/'PRD-01.md'
    manual.write_text('## warranty\n旧保修规则\n## noise\n旧噪声规则\n')
    monkeypatch.setattr(build,'ROOT',tmp_path)
    first=Retriever()
    manual.write_text('## warranty\n新的保修规则\n')
    second=Retriever()
    third=Retriever()
    try:
        assert first.collection != second.collection
        assert second.collection == third.collection
        assert 'PRD-01#noise' not in second.by_id
        assert len(second.rows)==1
        assert second.by_id['PRD-01#warranty']['text']=='新的保修规则'
    finally:
        first.close()
        second.close()
        third.close()
