import sqlite3
from contextlib import contextmanager

from src.settings import db_path

SCHEMA = '''
CREATE TABLE IF NOT EXISTS customers (id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS products (id TEXT PRIMARY KEY, name TEXT NOT NULL, part_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS warranty (
 serial TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id),
 product_id TEXT NOT NULL REFERENCES products(id), expires_on TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS parts_inventory (part_id TEXT PRIMARY KEY, quantity INTEGER NOT NULL CHECK(quantity>=0));
CREATE TABLE IF NOT EXISTS ticket_history (
 id TEXT PRIMARY KEY, customer_id TEXT NOT NULL REFERENCES customers(id), summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tickets (
 id TEXT PRIMARY KEY, trace_id TEXT UNIQUE NOT NULL, payload TEXT NOT NULL,
 result TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS approvals (
 ticket_id TEXT PRIMARY KEY REFERENCES tickets(id), reason TEXT NOT NULL,
 reviewer TEXT NOT NULL, consumed INTEGER NOT NULL DEFAULT 0,
 approved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS escalations (
 id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT UNIQUE NOT NULL REFERENCES tickets(id),
 reason TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS feedback (
 id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT NOT NULL REFERENCES tickets(id),
 reviewer TEXT NOT NULL, action TEXT NOT NULL, edited_draft TEXT, note TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS audit (
 id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, trace_id TEXT,
 actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
'''


@contextmanager
def connect(readonly=False):
    path = db_path()
    if readonly:
        conn = sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True, timeout=15)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=15)
        conn.execute('PRAGMA journal_mode=WAL')
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        yield conn
        if not readonly:
            conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize():
    with connect() as conn:
        conn.executescript(SCHEMA)
        # Additive, repeatable migration: preserve old business and workflow records.
        for table, column, spec in [('tickets', 'revision', 'INTEGER NOT NULL DEFAULT 1'),
                                    ('tickets', 'field_sources', "TEXT NOT NULL DEFAULT '{}'"),
                                    ('approvals', 'revision', 'INTEGER NOT NULL DEFAULT 1'),
                                    ('feedback', 'revision', 'INTEGER NOT NULL DEFAULT 1'),
                                    ('feedback', 'reason_code', "TEXT NOT NULL DEFAULT 'none'")]:
            if column not in {r['name'] for r in conn.execute(f'PRAGMA table_info({table})')}:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {spec}')
        conn.executescript("""
CREATE TABLE IF NOT EXISTS ticket_revisions (
 ticket_id TEXT NOT NULL REFERENCES tickets(id), revision INTEGER NOT NULL,
 trace_id TEXT NOT NULL, payload TEXT NOT NULL, result TEXT NOT NULL, field_sources TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(ticket_id, revision));
CREATE TABLE IF NOT EXISTS supplements (
 ticket_id TEXT NOT NULL REFERENCES tickets(id), request_id TEXT NOT NULL, request_hash TEXT NOT NULL,
 revision INTEGER NOT NULL, reviewer TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(ticket_id, request_id));
INSERT OR IGNORE INTO ticket_revisions(ticket_id,revision,trace_id,payload,result,field_sources)
 SELECT id,revision,trace_id,payload,result,field_sources FROM tickets;
""")
