"""Small, explicitly online E2E run; synthetic data and isolated business database."""
import argparse
import asyncio
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from data.generate import generate
from src.agent.graph import TicketAgent
from src.llm.client import LLMClient
from src.observability.trace import aggregate_usage, collect_calls
from src.retrieval.engine import Retriever
from src.settings import config
from src.tools.client import ToolGateway


async def main(args):
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='ticket-live-') as directory:
        os.environ.update(BUSINESS_DB=directory + '/business.db', BUSINESS_DATE=config()['reference_date'],
                          MCP_TRANSPORT='stdio', TRACE_PATH=str(output.with_suffix('.jsonl')))
        generate(False)
        engine = await Retriever.create(provider=args.provider)
        report = {'generated_at': datetime.now(timezone.utc).isoformat(), 'provider': args.provider,
                  'synthetic': True, 'scope': 'live_smoke_not_full_evaluation', 'backend': engine.backend,
                  'index_calls': engine.index_calls, 'index_latency_ms': engine.index_latency_ms,
                  'index_usage': aggregate_usage(engine.index_calls, args.provider), 'cases': []}
        examples = [
            {'text': '想知道登记保修还剩多久，另外更换的配件账上还有多少？', 'product_id': 'PRD-08',
             'serial': 'SN-0008', 'customer_id': 'CUS-008', 'part_id': 'PART-08'},
            {'text': '这次维修能走质保吗', 'product_id': 'PRD-09', 'serial': 'SN-0009', 'customer_id': 'CUS-009'},
        ]
        try:
            async with ToolGateway() as gateway:
                agent = TicketAgent(engine, gateway, provider=args.provider)
                for ticket in examples:
                    result = await agent.run(ticket)
                    with collect_calls() as judge_calls:
                        try:
                            judgment, _ = await LLMClient(args.provider).judge(result['draft'], result['evidence'] +
                                [{'id': f['source'], 'text': json.dumps(f, ensure_ascii=False)} for f in result['verified_facts']], ticket['text'])
                        except Exception as exc:
                            judgment = {'supported': None, 'error': type(exc).__name__}
                    report['cases'].append({'input': ticket, 'actual': result, 'judge': judgment, 'judge_calls': judge_calls})
                    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
                    print(json.dumps({'route': result['route'], 'refused': result['refused'], 'reasons': result['reasons'],
                                      'intents': result['plan']['intents'], 'usage': result['usage'], 'judge': judgment}, ensure_ascii=False), flush=True)
        finally:
            engine.close()
        report['pipeline_passed'] = engine.backend == 'semantic' and all(not r['actual']['refused'] for r in report['cases'])
        report['passed'] = engine.backend == 'semantic' and all(not r['actual']['refused'] and r['judge'].get('supported') is True for r in report['cases'])
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print('Live report:', output, 'passed:', report['passed'])
        if not report['passed']:
            raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--provider', choices=['hkust', 'openai', 'local'], default='hkust')
    parser.add_argument('--output', default='eval/live_smoke/report.json')
    asyncio.run(main(parser.parse_args()))
