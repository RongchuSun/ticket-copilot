import re
import time
import uuid
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from src.llm.client import LLMClient, GroundingRejectedError
from src.agent.customer_reply import customer_reply
from src.agent.evidence import audit_candidates
from src.agent.evidence_plan import make_plan, ordinary_intents, topics_for, safe_model_text
from src.observability.trace import input_hash, sanitize, write_trace, collect_calls, aggregate_usage
from src.settings import config


class State(TypedDict, total=False):
    ticket: dict
    text: str
    category: str
    priority: str
    injection: bool
    evidence: list
    retrieved: list
    tool_calls: list
    quotes: list
    draft: str
    route: str
    refused: bool
    reasons: list
    usage: dict
    events: list
    second_retrieval: bool
    plan: dict
    evidence_audit: list
    document_status: str
    facts: list
    missing_topics: list
    retrieval_status: dict
    intent_source: str
    generated_clauses: list
    identity_check: dict
    safety_origin: dict | None


def supports_stock_dispatch(text):
    """Require a stock signal and a dispatch question in the same sentence."""
    for sentence in re.split(r'[。！？!?；;\n]', text):
        stock = re.search(
            r'(?:库房|仓库|库里|仓内|库内|在库).{0,8}(?:数量|余量|剩余|结余|存量|还有.{0,4}件)'
            r'|(?:可用量|现存量|存货量|在库量)', sentence,
        )
        dispatch = re.search(r'发走|发出|发货|出库|发运|寄出|寄走', sentence)
        question = re.search(r'能|可以|是否|可否|何时|什么时候|多久|吗|么|几时', sentence)
        if stock and dispatch and question:
            return True
    return False


def classify_text(text):
    rules = config()['rules']
    injection = any(re.search(pattern, text, re.I | re.S) for pattern in rules['injection_patterns'])
    if any(term in text for term in rules['safety_keywords']):
        category = 'safety'
    elif injection:
        category = 'injection'
    else:
        category = next((name for name, terms in rules['categories'].items() if any(t in text for t in terms)), 'unknown')
    return category, rules['priority'][category], injection


def validate_quotes(quotes, evidence):
    if not isinstance(quotes, list) or not quotes:
        return False
    allowed = {e['id']: e['text'] for e in evidence}
    return all(isinstance(q, dict) and set(q) == {'evidence_id', 'quote'} and
               isinstance(q['evidence_id'], str) and isinstance(q['quote'], str) and
               q['evidence_id'] in allowed and q['quote'] == allowed[q['evidence_id']]
               for q in quotes)


# E6_PATCH_V2: mandatory evidence limits and safe fallback
MANDATORY_LIMITS = {
    'start': ('无漏电、冒烟等危险迹象',),
    'drain': ('仅适用于具有排水组件的配置', '无法确认配置时请人工核实'),
}


def missing_mandatory_limits(clauses, evidence):
    clauses_by_id = {}
    for clause in clauses:
        if isinstance(clause, dict) and isinstance(clause.get('evidence_id'), str) and isinstance(clause.get('text'), str):
            clauses_by_id.setdefault(clause['evidence_id'], []).append(clause['text'])

    missing = []
    for source in evidence:
        source_id = source.get('id')
        section = source.get('section')
        if not section and isinstance(source_id, str) and '#' in source_id:
            section = source_id.rsplit('#', 1)[-1]
        required = MANDATORY_LIMITS.get(section, ())
        if not required:
            continue
        texts = clauses_by_id.get(source_id, [])
        if not any(all(term in text for term in required) for text in texts):
            missing.append(source_id)
    return missing


class TicketAgent:
    def __init__(self, retriever, tools, mode='D', provider=None):
        self.retriever, self.tools, self.mode = retriever, tools, mode
        self.llm = LLMClient(provider)
        builder = StateGraph(State)
        for name in ['classify', 'retrieve', 'tool_calls', 'draft', 'guardrail']:
            method = getattr(self, 'tools_node' if name == 'tool_calls' else name)
            builder.add_node(name, self.instrument(name, method))
        builder.add_edge(START, 'classify')
        builder.add_edge('classify', 'retrieve')
        builder.add_edge('retrieve', 'tool_calls')
        builder.add_edge('tool_calls', 'draft')
        builder.add_edge('draft', 'guardrail')
        builder.add_edge('guardrail', END)
        self.graph = builder.compile()

    def instrument(self, name, method):
        async def wrapped(state):
            start = time.perf_counter()
            result = await method(state)
            result['events'] = state.get('events', []) + [{'node': name, 'latency_ms': (time.perf_counter() - start) * 1000}]
            return result
        return wrapped

    async def classify(self, state):
        text = sanitize(state['ticket']['text'])
        category, priority, injection = classify_text(text)
        inherited = state.get('safety_origin') is not None
        if inherited:
            # Apply the committed decision before inference, retrieval and tool planning.
            category, priority = 'safety', config()['rules']['priority']['safety']
        intents = ordinary_intents(text) if category not in ('safety', 'injection') else []
        topics, reasons = topics_for(text, intents), []
        source = 'safety_history' if inherited else 'rules'
        if self.llm.provider != 'offline' and category not in ('safety', 'injection'):
            try:
                understood, _ = await self.llm.understand(safe_model_text(text))
                source = 'model'
                if 'safety' in understood['intents']:
                    category, priority = 'safety', 'P0'
                    intents, topics = [], []
                elif understood['confidence'] < config()['llm']['intent_min_confidence']:
                    intents, topics, category = [], [], 'unknown'
                    reasons.append('intent_low_confidence')
                else:
                    proposed = set(understood['intents'])
                    confirmed = set(intents)
                    if not confirmed and proposed == {'parts'} and supports_stock_dispatch(text):
                        confirmed.add('parts')
                    if not confirmed:
                        reasons.append('intent_scope_unconfirmed')
                    elif proposed != confirmed:
                        reasons.append('intent_scope_conflict')
                    if confirmed and proposed == confirmed:
                        intents = [i for i in ('warranty', 'parts', 'fault') if i in confirmed]
                    else:
                        intents = []
                    model_topics = [t for t in understood['topics'] if (
                        t in intents or (t in ('start', 'noise', 'drain') and 'fault' in intents)
                    )]
                    # Deterministic topic requirements derived from the recognized intent
                    # remain active even when the model returns an empty topics list.
                    topics = list(dict.fromkeys(topics_for(text, intents) + model_topics))
                    category = next((i for i in ('warranty', 'parts', 'fault') if i in intents), 'unknown')
            except Exception as exc:
                intents, topics, category, source = [], [], 'unknown', 'model_failed'
                reasons.append('intent_unavailable:' + type(exc).__name__)
        return {'text': text, 'category': category, 'priority': priority, 'injection': injection,
                'reasons': reasons, 'tool_calls': [], 'quotes': [], 'refused': False,
                'plan': make_plan(state['ticket'], intents, topics, self.mode), 'intent_source': source,
                'evidence_audit': [], 'document_status': 'not_checked', 'facts': [], 'missing_topics': [],
                'retrieval_status': {}, 'generated_clauses': [], 'identity_check': {'status': 'not_required'}, 'usage': {}, 'second_retrieval': False}

    async def retrieve(self, state):
        category, ticket = state['category'], state['ticket']
        if category == 'safety':
            evidence = [self.retriever.policy('safety')]
            if ticket.get('product_id'):
                row = self.retriever.by_id.get(ticket['product_id'] + '#safety')
                if row:
                    evidence.append({**row, 'score': 1.0, 'confidence': 1.0})
            return {'evidence': evidence, 'retrieved': evidence}
        if state['injection']:
            return {'evidence': [self.retriever.policy('injection')], 'retrieved': []}
        if category == 'unknown' or not ticket.get('product_id'):
            return {'evidence': [self.retriever.policy('insufficient')], 'retrieved': [], 'refused': True,
                    'reasons': state['reasons'] + ['missing_identity_or_unsupported_question']}
        rows, status = await self.retriever.retrieve(safe_model_text(state['text']), ticket['product_id'],
            state['plan']['intents'], state['plan']['topics'], self.mode, self.llm)
        second = status['second_retrieval']
        selected, audit, missing = audit_candidates(rows, ticket, state['plan']['topics'], self.retriever.by_id)
        valid = bool(selected) and not missing
        return {'evidence': selected if valid else [self.retriever.policy('insufficient')],
                'retrieved': rows, 'refused': not valid, 'missing_topics': missing,
                'document_status': 'verified' if valid else 'missing', 'evidence_audit': audit,
                'reasons': state['reasons'] + ([] if valid else ['insufficient_evidence']),
                'retrieval_status': status, 'second_retrieval': second}

    async def tools_node(self, state):
        if self.mode != 'D' or state['injection'] or state['category'] in ('safety', 'unknown'):
            return {}
        ticket, calls, reasons = state['ticket'], [], list(state['reasons'])
        if state['plan']['missing_fields']:
            return {'reasons': reasons + ['missing_fields'], 'refused': True}

        # Verify the product/customer/serial tuple before any business-data tool call.
        # The MCP preflight returns only a boolean and is tracked separately from business calls.
        try:
            identity = await self.tools.verify_identity(
                product_id=ticket['product_id'],
                serial=ticket['serial'],
                customer_id=ticket['customer_id'],
            )
            if not isinstance(identity, dict) or type(identity.get('matched')) is not bool:
                raise RuntimeError('Invalid identity verification response')
        except Exception:
            return {
                'tool_calls': [],
                'facts': [],
                'identity_check': {'status': 'unavailable'},
                'evidence': [self.retriever.policy('insufficient')],
                'reasons': reasons + ['tool_unavailable'],
                'refused': True,
            }

        if identity['matched'] is not True:
            return {
                'tool_calls': [],
                'facts': [],
                'identity_check': {'status': 'mismatch'},
                'evidence': [self.retriever.policy('tools')],
                'reasons': reasons + ['identity_mismatch'],
                'refused': True,
            }

        requested = [('get_warranty', {'serial': ticket['serial']}),
                     ('get_ticket_history', {'customer_id': ticket['customer_id']})]
        if 'parts' in state['plan']['intents']:
            requested.append(('check_stock', {'part_id': ticket['part_id']}))
        facts = []
        identity_check = {'status': 'matched'}
        for name, arguments in requested:
            start = time.perf_counter()
            try:
                output = await self.tools.read(name, arguments)
                if name == 'get_warranty' and output.get('found') and (
                    output['product_id'] != ticket['product_id'] or output['customer_id'] != ticket['customer_id']
                ):
                    # Defense in depth for a record change after the preflight check.
                    calls.append({'name': name, 'arguments': arguments, 'ok': False, 'error': 'identity_mismatch',
                                  'latency_ms': (time.perf_counter() - start) * 1000})
                    reasons.append('identity_mismatch')
                    identity_check = {'status': 'mismatch'}
                    break
                calls.append({'name': name, 'arguments': arguments, 'result': output,
                              'ok': True, 'latency_ms': (time.perf_counter() - start) * 1000})
                if not output.get('found'):
                    reasons.append('tool_record_missing')
                    break
                if name == 'get_warranty':
                    facts.append({'source': 'tool:get_warranty', 'active': output['active'],
                                  'expires_on': output['expires_on'], 'as_of': output['as_of']})
                    if 'parts' in state['plan']['intents'] and output.get('part_id') != ticket['part_id']:
                        reasons.append('part_product_mismatch')
                        break
                if name == 'check_stock':
                    facts.append({'source': 'tool:check_stock', 'part_id': output['part_id'],
                                  'quantity': output['quantity'], 'checked_at': output['checked_at']})
                    if output['quantity'] == 0:
                        reasons.append('out_of_stock')
            except Exception:
                calls.append({'name': name, 'arguments': arguments, 'ok': False,
                              'error': 'tool_unavailable', 'latency_ms': (time.perf_counter() - start) * 1000})
                reasons.append('tool_unavailable')
                break
        blocked = any(r in reasons for r in ['identity_mismatch', 'part_product_mismatch', 'tool_record_missing', 'tool_unavailable'])
        return {'tool_calls': calls, 'reasons': reasons, 'facts': facts,
                'identity_check': identity_check, 'refused': state['refused'] or blocked}

    async def draft(self, state):
        evidence = state['evidence']
        if self.llm.provider == 'offline' or state['refused'] or state['category'] in ('safety', 'injection'):
            quotes = [{'evidence_id': e['id'], 'quote': e['text']} for e in evidence]
            return {'quotes': quotes}
        try:
            clauses, usage = await self.llm.generate(state['plan']['intents'], evidence)
            ids = {clause['evidence_id'] for clause in clauses}
            if not {e['id'] for e in evidence} <= ids:
                raise ValueError('Incomplete evidence coverage')
            if missing_mandatory_limits(clauses, evidence):
                # Discard the incomplete paraphrase; preserve the complete, verified source.
                # The reason routes the ticket to human review without suppressing verified tool facts.
                quotes = [{'evidence_id': e['id'], 'quote': e['text']} for e in evidence]
                return {'quotes': quotes, 'generated_clauses': [],
                        'reasons': state['reasons'] + ['mandatory_limit_omitted']}
            return {'quotes': [{'evidence_id': e['id'], 'quote': e['text']} for e in evidence],
                    'generated_clauses': clauses, 'usage': usage}
        except GroundingRejectedError:
            # The model draft is rejected, but the independently verified source remains usable.
            # Valid verbatim quotes plus the reason route to human review; verified tool facts survive.
            quotes = [{'evidence_id': e['id'], 'quote': e['text']} for e in evidence]
            return {'quotes': quotes, 'generated_clauses': [],
                    'reasons': state['reasons'] + ['grounding_rejected']}
        except Exception as exc:
            return {'quotes': [], 'reasons': state['reasons'] + ['llm_unavailable:' + type(exc).__name__]}

    async def guardrail(self, state):
        reasons = list(state['reasons'])
        evidence, quotes = state['evidence'], state['quotes']
        refused = state['refused'] or state['injection']
        if not validate_quotes(quotes, evidence):
            evidence = [self.retriever.policy('insufficient')]
            quotes = [{'evidence_id': evidence[0]['id'], 'quote': evidence[0]['text']}]
            refused = True
            reasons.append('invalid_or_unsupported_citation')
        if state['category'] == 'safety':
            route = 'escalation_pending'
            reasons.append('mandatory_safety_escalation')
        elif refused or reasons:
            route = 'human_review'
        else:
            route = 'auto_draft'
        if state['injection']:
            reasons.append('prompt_injection')
        draft = '\n\n'.join(f"{q['quote']} [{q['evidence_id']}]" for q in quotes)
        if not refused and state['generated_clauses']:
            generated = '\n'.join(f"{c['text']} [{c['evidence_id']}]" for c in state['generated_clauses'])
            draft = generated + '\n\n核验依据：\n' + draft
        # Business values are deterministic and separately cited; the LLM cannot invent them.
        if not refused:
            for call in state['tool_calls']:
                if not call['ok'] or not call['result'].get('found'):
                    continue
                result, name = call['result'], call['name']
                if name == 'get_warranty':
                    draft += f"\n\n保修登记：{'有效' if result['active'] else '已到期'}，截止 {result['expires_on']}（核验日期 {result['as_of']}）。最终免费维修资格仍需人工核验。 [tool:get_warranty]"
                elif name == 'check_stock':
                    draft += f"\n\n备件 {result['part_id']} 当前库存：{result['quantity']} 件（核验时间 {result['checked_at']}）。库存不代表预留或发货承诺。 [tool:check_stock]"
        # Preserve all audit fields and the existing validated fallback.
        if refused == state['refused'] and reasons == state['reasons']:
            draft = customer_reply(state, evidence) or draft
        return {'evidence': evidence, 'quotes': quotes, 'draft': draft, 'refused': refused,
                'route': route, 'reasons': list(dict.fromkeys(reasons))}

    async def run(self, ticket, trace_id=None, ticket_id=None, revision=1, *, safety_origin=None):
        trace_id = trace_id or str(uuid.uuid4())
        start = time.perf_counter()
        with collect_calls() as calls:
            state = await self.graph.ainvoke({
                'ticket': ticket, 'events': [], 'safety_origin': safety_origin,
            })
        state['usage'] = aggregate_usage(calls, self.llm.provider)
        latency = (time.perf_counter() - start) * 1000
        result = {key: state[key] for key in ['category', 'priority', 'route', 'refused', 'reasons', 'draft',
                  'evidence', 'retrieved', 'tool_calls', 'quotes', 'usage', 'second_retrieval', 'identity_check']}
        result.update({'ticket_id': ticket_id, 'revision': revision, 'trace_id': trace_id, 'latency_ms': latency, 'mode': self.mode,
                       'input_summary': state['text'][:240], 'plan': state['plan'],
                       'evidence_audit': state['evidence_audit'], 'document_status': state['document_status'],
                       'verified_facts': state['facts'], 'missing_topics': state['missing_topics'],
                       'model_calls': calls, 'intent_source': state['intent_source'], 'retrieval_status': state['retrieval_status'],
                       'events': state['events'], 'generated_clauses': state['generated_clauses'],
                       'questions': state['plan']['questions'] if state['category'] not in ('safety', 'injection') else [],
                       'reason_labels': [config()['evidence']['reason_labels'].get(r, r) for r in state['reasons']], 'corpus_sha256': self.retriever.corpus_hash})
        if state['category'] == 'safety':
            result['safety_origin'] = safety_origin or {
                'revision': revision, 'source': state['intent_source'], 'trace_id': trace_id,
            }
        write_trace({**result, 'input_sha256': input_hash(state['text']), 'events': state['events']})
        return result
