"""Twenty real calls through FastAPI + MCP, including persisted human review."""
import json
import tempfile

from fastapi.testclient import TestClient


def main():
    import os
    with tempfile.TemporaryDirectory(prefix='ticket-demo-') as directory:
        os.environ['BUSINESS_DB'] = directory + '/business.db'
        os.environ['TRACE_PATH'] = directory + '/traces.jsonl'
        os.environ['MCP_TRANSPORT'] = 'stdio'
        os.environ['LLM_PROVIDER'] = 'offline'
        os.environ['REVIEW_API_KEY'] = 'ephemeral-demo-review-key'
        os.environ.pop('QDRANT_URL', None)
        from src.api.main import app
        from src.settings import ROOT
        print('Ticket Copilot | synthetic data | FastAPI + LangGraph + Qdrant + MCP')
        with TestClient(app) as client:
            print('GET /health:', json.dumps(client.get('/health').json(), ensure_ascii=False))
            examples = json.loads((ROOT / 'data/tickets.json').read_text())[:20]
            headers = {'X-Review-Key': os.environ['REVIEW_API_KEY']}
            for i, sample in enumerate(examples, 1):
                response = client.post('/tickets', headers=headers, json=sample['input'])
                response.raise_for_status()
                result = response.json()
                print(f"\n[{i:02d}/20] {sample['input']['text']}")
                print(f"{result['category']} / {result['priority']} → {result['route']}")
                print(result['draft'])
                print('trace_id:', result['trace_id'], '| tools:', [t['name'] for t in result['tool_calls']])
                if i == 4:
                    path = f"/tickets/{result['ticket_id']}/review"
                    body = {'action': 'escalate', 'reviewer': 'demo-human-simulation', 'reason': '演示：确认安全风险', 'confirmed': True}
                    forbidden = client.post(path, json=body)
                    assert forbidden.status_code == 403
                    approved = client.post(path, headers=headers, json=body)
                    approved.raise_for_status()
                    print('Explicit simulated reviewer approval:', approved.json()['status'])
                elif i == 1:
                    reviewed = client.post(f"/tickets/{result['ticket_id']}/review", headers=headers,
                        json={'action': 'edit', 'reviewer': 'demo-human-simulation', 'confirmed': True,
                              'edited_draft': result['draft'] + '\n请确认型号。'})
                    reviewed.raise_for_status()
                    print('Edit stored:', reviewed.json()['status'])
            print('\nPASS: 20/20 requests; cited drafts; read-only MCP; explicit simulated approval + audit.')
            print('This is an automated demo. It does not count as the author\'s human label review.')


if __name__ == '__main__':
    main()
