import json

from src.db import connect
from src.settings import business_date
from datetime import datetime, timezone


def verify_ticket_identity(product_id: str, serial: str, customer_id: str) -> dict:
    """Return only whether the supplied identifiers match the serial registration."""
    with connect(readonly=True) as conn:
        row = conn.execute(
            'SELECT product_id, customer_id FROM warranty WHERE serial=?', (serial,)
        ).fetchone()
    return {'matched': bool(row and row['product_id'] == product_id and row['customer_id'] == customer_id)}


def get_warranty(serial: str) -> dict:
    with connect(readonly=True) as conn:
        row = conn.execute('SELECT * FROM warranty WHERE serial=?', (serial,)).fetchone()
    if not row:
        return {'found': False, 'serial': serial}
    with connect(readonly=True) as conn:
        product = conn.execute('SELECT part_id FROM products WHERE id=?', (row['product_id'],)).fetchone()
    as_of = business_date()
    return {**dict(row), 'part_id': product['part_id'], 'found': True,
            'active': row['expires_on'] >= as_of, 'as_of': as_of}


def check_stock(part_id: str) -> dict:
    with connect(readonly=True) as conn:
        row = conn.execute('SELECT * FROM parts_inventory WHERE part_id=?', (part_id,)).fetchone()
    return {'found': bool(row), 'checked_at': datetime.now(timezone.utc).isoformat(), **(dict(row) if row else {'part_id': part_id})}


def get_ticket_history(customer_id: str) -> dict:
    with connect(readonly=True) as conn:
        customer = conn.execute('SELECT id FROM customers WHERE id=?', (customer_id,)).fetchone()
        rows = conn.execute('SELECT id, summary FROM ticket_history WHERE customer_id=? ORDER BY id LIMIT 20', (customer_id,)).fetchall()
    return {'found': bool(customer), 'customer_id': customer_id, 'tickets': [dict(row) for row in rows]}


def create_escalation(ticket_id: str, reason: str) -> dict:
    """Consume a durable human approval, atomically; callers cannot self-approve."""
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        approval = conn.execute('SELECT * FROM approvals WHERE ticket_id=?', (ticket_id,)).fetchone()
        if not approval or approval['reason'] != reason:
            raise PermissionError('Human approval matching ticket and reason is required.')
        existing = conn.execute('SELECT * FROM escalations WHERE ticket_id=?', (ticket_id,)).fetchone()
        if existing:
            return dict(existing)
        if approval['consumed']:
            raise PermissionError('Approval has already been consumed.')
        ticket = conn.execute('SELECT * FROM tickets WHERE id=?', (ticket_id,)).fetchone()
        if approval['revision'] != ticket['revision'] or ticket['status'] != 'escalation_approved':
            raise PermissionError('Approval revision or workflow status is no longer valid.')
        cursor = conn.execute('INSERT INTO escalations(ticket_id,reason) VALUES (?,?)', (ticket_id, reason))
        conn.execute('UPDATE approvals SET consumed=1 WHERE ticket_id=?', (ticket_id,))
        conn.execute("UPDATE tickets SET status='escalated' WHERE id=?", (ticket_id,))
        conn.execute('INSERT INTO audit(ticket_id,trace_id,actor,action,detail) VALUES (?,?,?,?,?)',
                     (ticket_id, ticket['trace_id'], approval['reviewer'], 'escalation_created', json.dumps({'reason': reason}, ensure_ascii=False)))
        return {'id': cursor.lastrowid, 'ticket_id': ticket_id, 'reason': reason}
