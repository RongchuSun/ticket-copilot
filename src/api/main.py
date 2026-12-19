import hmac
import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException

from data.generate import generate
from src.agent.graph import TicketAgent
from src.agent.verified_reply import VerifiedReplyAgent
from src.db import connect, initialize
from src.models import ReviewInput, SupplementInput, TicketInput
from src.agent.conversation import merge_supplement
from src.observability.trace import input_hash
from src.observability.trace import sanitize
from src.retrieval.engine import Retriever
from src.settings import db_path
from src.tools.client import ToolGateway


def safety_origin(conn, ticket):
    """Use committed server results only, including older tickets that lost their safety route."""
    def decision(row):
        result = json.loads(row['result'])
        if (result.get('category') == 'safety' or result.get('route') == 'escalation_pending'
                or 'mandatory_safety_escalation' in result.get('reasons', [])):
            return {'revision': row['revision'], 'trace_id': row['trace_id'],
                    'source': result.get('intent_source', 'legacy')}
        return None

    history = conn.execute(
        'SELECT revision, trace_id, result FROM ticket_revisions '
        'WHERE ticket_id=? AND revision<=? ORDER BY revision',
        (ticket['id'], ticket['revision']),
    )
    for row in history:
        origin = decision(row)
        if origin is not None:
            return origin
    return decision(ticket)


def reviewer_access(x_review_key: str = Header(default='')):
    expected = os.getenv('REVIEW_API_KEY', '')
    if not expected:
        raise HTTPException(503, 'Review key is not configured; run make setup.')
    if not hmac.compare_digest(expected, x_review_key):
        raise HTTPException(403, 'Review key required.')


@asynccontextmanager
async def lifespan(app):
    if not db_path().exists():
        generate(write_artifacts=False)
    initialize()
    retrieval = await Retriever.create(
        url=os.getenv('QDRANT_URL') or None,
        path=os.getenv('QDRANT_PATH', 'runtime/qdrant') or None,
    )
    try:
        async with ToolGateway() as gateway:
            enabled = os.getenv('COPILOT_VERIFIED_REPLY', '0') == '1'
            agent_type = VerifiedReplyAgent if enabled else TicketAgent
            app.state.agent = agent_type(retrieval, gateway)
            app.state.gateway = gateway
            yield
    finally:
        retrieval.close()


app = FastAPI(title='Ticket Copilot · 合成数据演示', lifespan=lifespan)


@app.get('/health')
async def health():
    try:
        with connect(readonly=True) as conn:
            conn.execute('SELECT 1 FROM products LIMIT 1').fetchone()
        async with asyncio.timeout(3):
            await app.state.gateway.session.send_ping()
        ready = await asyncio.to_thread(app.state.agent.retriever.client.collection_exists,
                                        app.state.agent.retriever.collection)
        if not ready:
            raise RuntimeError('Missing collection')
    except Exception:
        raise HTTPException(503, 'A required database, MCP or retrieval dependency is unavailable.') from None
    return {'status': 'ok', 'synthetic_data': True, 'provider': app.state.agent.llm.provider,
            'verified_reply': isinstance(app.state.agent, VerifiedReplyAgent),
            'corpus_sha256': app.state.agent.retriever.corpus_hash,
            'retrieval_backend': app.state.agent.retriever.backend,
            'index_reused': app.state.agent.retriever.index_reused,
            'index_model_calls': app.state.agent.retriever.index_calls,
            'index_latency_ms': app.state.agent.retriever.index_latency_ms}


@app.post('/tickets', status_code=201)
async def submit(payload: TicketInput, x_review_key: str = Header(default="")):
    if x_review_key:
        reviewer_access(x_review_key)
    ticket_id, trace_id = str(uuid.uuid4()), str(uuid.uuid4())
    data = payload.model_dump(exclude_none=True)
    data['text'] = sanitize(data['text'])
    result = await app.state.agent.run(data, trace_id, ticket_id=ticket_id, revision=1)
    result['ticket_id'] = ticket_id
    with connect() as conn:
        conn.execute('INSERT INTO tickets(id,trace_id,payload,result) VALUES (?,?,?,?)',
                     (ticket_id, trace_id, json.dumps(data, ensure_ascii=False), json.dumps(result, ensure_ascii=False)))
        conn.execute('INSERT INTO audit(ticket_id,trace_id,actor,action,detail) VALUES (?,?,?,?,?)',
                     (ticket_id, trace_id, 'agent', 'draft_created', result['route']))
        sources = {key: 1 for key in data}
        conn.execute('UPDATE tickets SET field_sources=? WHERE id=?', (json.dumps(sources), ticket_id))
        conn.execute('INSERT INTO ticket_revisions(ticket_id,revision,trace_id,payload,result,field_sources) VALUES (?,?,?,?,?,?)',
                     (ticket_id, 1, trace_id, json.dumps(data, ensure_ascii=False), json.dumps(result, ensure_ascii=False), json.dumps(sources)))
    return result if x_review_key else {k: result[k] for k in ('ticket_id', 'trace_id', 'revision', 'route', 'questions')}


@app.get('/tickets', dependencies=[Depends(reviewer_access)])
def list_tickets():
    with connect(readonly=True) as conn:
        rows = conn.execute('SELECT * FROM tickets ORDER BY created_at DESC, rowid DESC LIMIT 100').fetchall()
    return [{**dict(row), 'payload': json.loads(row['payload']), 'result': json.loads(row['result'])} for row in rows]


@app.get('/tickets/{ticket_id}', dependencies=[Depends(reviewer_access)])
def get_ticket(ticket_id: str):
    with connect(readonly=True) as conn:
        row = conn.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        revisions = conn.execute('SELECT * FROM ticket_revisions WHERE ticket_id=? ORDER BY revision', (ticket_id,)).fetchall()
        feedback = conn.execute('SELECT * FROM feedback WHERE ticket_id=? ORDER BY id', (ticket_id,)).fetchall()
        audit = conn.execute('SELECT * FROM audit WHERE ticket_id=? ORDER BY id', (ticket_id,)).fetchall()
    if not row:
        raise HTTPException(404, 'Ticket not found')
    return {**dict(row), 'payload': json.loads(row['payload']), 'result': json.loads(row['result']),
            'revisions': [dict(r) for r in revisions], 'field_sources': json.loads(row['field_sources']),
            'feedback': [dict(r) for r in feedback], 'audit': [dict(r) for r in audit]}


@app.post('/tickets/{ticket_id}/review', dependencies=[Depends(reviewer_access)])
async def review(ticket_id: str, payload: ReviewInput):
    if not payload.confirmed:
        raise HTTPException(422, 'Explicit human confirmation is required.')
    reason = sanitize(payload.reason.strip())
    edited = sanitize(payload.edited_draft, normalize=False) if payload.edited_draft else None
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        if not row:
            raise HTTPException(404, 'Ticket not found')
        if payload.expected_revision != row['revision']:
            raise HTTPException(409, 'Stale revision; refresh before reviewing.')
        result = json.loads(row['result'])
        if payload.action == 'escalate' and row['status'] == 'escalated':
            existing = conn.execute('SELECT * FROM escalations WHERE ticket_id=?', (ticket_id,)).fetchone()
            if existing['reason'] != reason:
                raise HTTPException(409, 'Retry must use the originally approved reason.')
            return {'status': 'escalated', 'escalation': dict(existing)}
        if row['status'] not in ('pending', 'escalation_approved'):
            raise HTTPException(409, 'Ticket has already been reviewed.')
        if payload.action != 'escalate' and safety_origin(conn, row) is not None:
            raise HTTPException(409, 'Safety tickets require escalation; they cannot be approved as ordinary drafts.')
        if row['status'] == 'escalation_approved' and payload.action != 'escalate':
            raise HTTPException(409, 'Approved escalation must be completed first.')
        if payload.action == 'approve' and result['refused']:
            raise HTTPException(409, 'Unverified draft cannot be approved without resolving the evidence gap.')
        if payload.action == 'edit':
            if not edited or not any(f"[{e['id']}]" in edited for e in result['evidence']):
                raise HTTPException(422, 'Edited draft must keep at least one source citation for human accountability.')
        if payload.action == 'escalate':
            if not reason:
                raise HTTPException(422, 'Escalation reason is required.')
            approval = conn.execute('SELECT * FROM approvals WHERE ticket_id=?', (ticket_id,)).fetchone()
            if approval and approval['reason'] != reason:
                raise HTTPException(409, 'Retry must use the originally approved reason.')
            conn.execute('INSERT OR IGNORE INTO approvals(ticket_id,reason,reviewer,revision) VALUES (?,?,?,?)',
                         (ticket_id, reason, sanitize(payload.reviewer), row['revision']))
            status = 'escalation_approved'
        else:
            status = {'approve': 'approved', 'edit': 'edited', 'reject': 'rejected'}[payload.action]
        if row['status'] == 'pending':
            conn.execute('INSERT INTO feedback(ticket_id,reviewer,action,edited_draft,note,revision,reason_code) VALUES (?,?,?,?,?,?,?)',
                         (ticket_id, sanitize(payload.reviewer), payload.action, edited, reason, row['revision'], payload.reason_code))
            conn.execute('INSERT INTO audit(ticket_id,trace_id,actor,action,detail) VALUES (?,?,?,?,?)',
                         (ticket_id, row['trace_id'], sanitize(payload.reviewer), 'human_' + payload.action, reason))
        conn.execute('UPDATE tickets SET status=? WHERE id=?', (status, ticket_id))
    if payload.action == 'escalate':
        try:
            escalation = await app.state.gateway.execute_approved_escalation(ticket_id, reason)
        except Exception:
            raise HTTPException(503, 'Approval is saved; MCP failed. Retry the same review to finish safely.') from None
        return {'status': 'escalated', 'escalation': escalation}
    return {'status': status, 'ticket_id': ticket_id}


@app.post('/tickets/{ticket_id}/supplements', dependencies=[Depends(reviewer_access)])
async def supplement(ticket_id: str, payload: SupplementInput):
    patch = payload.fields.model_dump(exclude_unset=True)
    if not patch or patch.get('text', '') is None:
        raise HTTPException(422, 'Provide at least one structured field or supplementary text.')
    if 'text' in patch:
        patch['text'] = sanitize(patch['text'])
    digest = input_hash(json.dumps({'revision': payload.expected_revision, 'fields': patch,
                                   'reviewer': sanitize(payload.reviewer)}, sort_keys=True))

    def replay(conn):
        receipt = conn.execute('SELECT * FROM supplements WHERE ticket_id=? AND request_id=?',
                               (ticket_id, payload.request_id)).fetchone()
        if receipt:
            if receipt['request_hash'] != digest:
                raise HTTPException(409, 'Request ID already used with different content.')
            previous = conn.execute('SELECT result FROM ticket_revisions WHERE ticket_id=? AND revision=?',
                                    (ticket_id, receipt['revision'])).fetchone()
            return json.loads(previous['result'])

    with connect(readonly=True) as conn:
        # Read the ticket and its history from a single snapshot. Keep the write CAS below.
        conn.execute('BEGIN')
        previous = replay(conn)
        if previous:
            return previous
        row = conn.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        origin = safety_origin(conn, row) if row is not None else None
    if not row:
        raise HTTPException(404, 'Ticket not found')
    if row['revision'] != payload.expected_revision or row['status'] != 'pending':
        raise HTTPException(409, 'Refresh: revision changed or ticket has already been reviewed.')
    revision = row['revision'] + 1
    data, sources = merge_supplement(json.loads(row['payload']), patch, json.loads(row['field_sources']), revision)
    if len(data['text']) > 8000:
        raise HTTPException(422, 'Conversation is too long; open a new ticket.')
    result = await app.state.agent.run(
        data, ticket_id=ticket_id, revision=revision, safety_origin=origin,
    )
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        previous = replay(conn)
        if previous:
            return previous
        encoded = (json.dumps(data, ensure_ascii=False), json.dumps(result, ensure_ascii=False), json.dumps(sources))
        updated = conn.execute("UPDATE tickets SET payload=?,result=?,field_sources=?,revision=?,trace_id=? WHERE id=? AND revision=? AND status='pending'",
                               (*encoded, revision, result['trace_id'], ticket_id, payload.expected_revision))
        if updated.rowcount != 1:
            raise HTTPException(409, 'Concurrent review or supplement; refresh and retry.')
        conn.execute('INSERT INTO ticket_revisions(ticket_id,revision,trace_id,payload,result,field_sources) VALUES (?,?,?,?,?,?)',
                     (ticket_id, revision, result['trace_id'], *encoded))
        conn.execute('INSERT INTO supplements(ticket_id,request_id,request_hash,revision,reviewer) VALUES (?,?,?,?,?)',
                     (ticket_id, payload.request_id, digest, revision, sanitize(payload.reviewer)))
        conn.execute('INSERT INTO audit(ticket_id,trace_id,actor,action,detail) VALUES (?,?,?,?,?)',
                     (ticket_id, result['trace_id'], sanitize(payload.reviewer), 'supplement',
                      json.dumps({'revision': revision, 'fields': list(patch)})))
    return result


@app.get('/analytics', dependencies=[Depends(reviewer_access)])
def analytics():
    from collections import Counter
    with connect(readonly=True) as conn:
        tickets = conn.execute('SELECT status,result FROM tickets').fetchall()
        feedback = conn.execute('SELECT action,reason_code FROM feedback').fetchall()
    results = [json.loads(row['result']) for row in tickets]
    calls = [call for result in results for call in result['tool_calls']]
    return {'scope': 'current_database_synthetic_poc', 'tickets': len(tickets),
            'status': dict(Counter(row['status'] for row in tickets)),
            'reasons': dict(Counter(reason for r in results for reason in r['reasons'])),
            'tool_calls': len(calls), 'tool_failures': sum(not c['ok'] for c in calls),
            'review_actions': dict(Counter(row['action'] for row in feedback)),
            'edit_reasons': dict(Counter(row['reason_code'] for row in feedback if row['action'] == 'edit')),
            'mean_agent_ms': sum(r['latency_ms'] for r in results) / len(results) if results else None}
