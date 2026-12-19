import hashlib
import json
import re

from src.settings import ROOT


def chunks():
    result = []
    for path in sorted((ROOT / 'data/manuals').glob('*.md')):
        source = path.read_text()
        for section, body in re.findall(r'^## ([\w-]+)\n(.*?)(?=^## |\Z)', source, re.M | re.S):
            result.append({'id': f'{path.stem}#{section}', 'document': path.name,
                           'section': section, 'text': body.strip(),
                           'product_id': path.stem if path.stem.startswith('PRD-') else None,
                           'version': hashlib.sha256(source.encode()).hexdigest(),
                           'content_sha256': hashlib.sha256(body.strip().encode()).hexdigest(),
                           'active': True, 'source': str(path.relative_to(ROOT)), 'chunk_version': 'heading-v2'})
    if not result:
        raise RuntimeError('No manuals found; run make setup.')
    return result


def fingerprint(rows):
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


if __name__ == '__main__':
    from src.retrieval.engine import Retriever
    retriever = Retriever()
    print(json.dumps({'chunks': len(retriever.rows), 'corpus_sha256': retriever.corpus_hash}))
    retriever.close()
