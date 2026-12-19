"""Optional mode D preflight and evidence-backed reply templates."""
from src.agent.customer_reply import customer_reply
from src.agent.evidence import audit_candidates
from src.agent.graph import TicketAgent


class VerifiedReplyAgent(TicketAgent):
    """API opt-in. No shared request state across tickets."""
    async def retrieve(self, state):
        ticket = state['ticket']
        plan = state['plan']
        if (self.mode != 'D' or state['injection'] or state.get('safety_origin')
                or state['category'] not in ('warranty', 'parts', 'fault')
                or not ticket.get('product_id') or state['reasons']):
            return await super().retrieve(state)

        def blocked(reason, evidence, identity):
            return dict(evidence=evidence, retrieved=[], refused=True, reasons=[reason],
                        identity_check={'status': identity},
                        retrieval_status={'backend': 'local_reference', 'skipped_for': reason},
                        document_status='direct_reference')

        # Direct lookup only for a unique, active, same-product manual section.
        if plan['missing_fields']:
            if plan['missing_fields'] == ['part_id'] and plan['intents'] == ['parts']:
                key = ticket['product_id'] + '#parts'
                row = self.retriever.by_id.get(key)
                if (row and row.get('id') == key and row.get('active') is True
                        and row.get('section') == 'parts' and row.get('version')
                        and row.get('product_id') == ticket['product_id'] and row.get('text')):
                    selected, audit, missing = audit_candidates([row], ticket, plan['topics'], self.retriever.by_id)
                    if selected and not missing:
                        return blocked('missing_fields', selected, 'not_required') | {'evidence_audit': audit}
            return await super().retrieve(state)
        if not plan['tools_eligible'] or plan['intents'] not in (['parts'], ['warranty']):
            return await super().retrieve(state)
        try:
            response = await self.tools.verify_identity(
                product_id=ticket['product_id'], serial=ticket['serial'], customer_id=ticket['customer_id'])
            if not isinstance(response, dict) or type(response.get('matched')) is not bool:
                raise ValueError('invalid verification result')
        except Exception:
            return blocked('tool_unavailable', [self.retriever.policy('insufficient')], 'unavailable')
        if not response['matched']:
            return blocked('identity_mismatch', [self.retriever.policy('tools')], 'mismatch')
        # Retain the original fresh verification immediately before business reads.
        return await super().retrieve(state)

    async def tools_node(self, state):
        if state['retrieval_status'].get('skipped_for'):
            return {'tool_calls': [], 'facts': [], 'refused': True}
        return await super().tools_node(state)

    async def draft(self, state):
        if self.mode == 'D' and eligible(state) and not (
                state['retrieval_status'].get('errors') or state['retrieval_status'].get('fallback_reason')
                or state['retrieval_status'].get('backend') == 'bm25_fallback'):
            return {'quotes': [{'evidence_id': r['id'], 'quote': r['text']} for r in state['evidence']],
                    'generated_clauses': [],
                    'retrieval_status': {**state['retrieval_status'], 'reply_strategy': 'verified_template'}}
        return await super().draft(state)


def eligible(state):
    if (state['refused'] or state.get('safety_origin') or state['injection']
            or state['category'] not in ('parts', 'warranty')
            or state['plan']['intents'] != [state['category']]
            or state['plan']['topics'] != [state['category']]
            or state['document_status'] != 'verified'
            or state['identity_check'].get('status') != 'matched'
            or set(state['reasons']) - {'out_of_stock'}
            or len(state['evidence']) != 1):
        return False
    ticket = state['ticket']
    row = state['evidence'][0]
    if (row.get('active') is not True or row.get('product_id') != ticket['product_id']
            or row.get('id') != ticket['product_id'] + '#' + state['category']
            or row.get('section') != state['category'] or not row.get('version')):
        return False
    calls = state['tool_calls']
    expected = ['get_warranty', 'get_ticket_history']
    if state['category'] == 'parts':
        expected.append('check_stock')
    if [c['name'] for c in calls] != expected or not all(
            c.get('ok') is True and c['result'].get('found') is True for c in calls):
        return False
    reg = calls[0]['result']
    if any(reg.get(k) != ticket[k] for k in ('serial', 'product_id', 'customer_id')):
        return False
    if state['category'] == 'parts':
        stock = calls[-1]['result']
        if stock.get('quantity') == 0 and '不得承诺发货日期' not in row['text']:
            return False
        if not stock.get('checked_at') or not (reg.get('part_id') == ticket['part_id'] == stock.get('part_id')):
            return False
    return bool(customer_reply(state, state['evidence']))
