from pathlib import Path
import os, sqlite3
from contextlib import contextmanager
from contextvars import ContextVar

USER = ContextVar("workspace_user", default=None)
GUEST_DB = ContextVar("guest_database", default=None)

def data_path():
    user = USER.get()
    if GUEST_DB.get() is not None: raise RuntimeError("Guest storage is memory-only")
    return DATA / "accounts" / user if user else DATA

@contextmanager
def guest_scope():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA temp_store=MEMORY")
    token = GUEST_DB.set(c)
    try:
        init()
        yield
    finally:
        GUEST_DB.reset(token)
        c.close()

DATA = Path(os.environ.get('DOCINTEL_DATA', Path(__file__).resolve().parents[2] / 'data')).resolve()

@contextmanager
def db():
    guest = GUEST_DB.get()
    if guest is not None:
        with guest: yield guest
        return
    path = data_path()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(path / 'docintel.sqlite3', timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA secure_delete=ON')
    conn.execute('PRAGMA temp_store=MEMORY')
    try:
        with conn:
            yield conn
    finally:
        conn.close()

def init():
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, name TEXT NOT NULL, hash TEXT UNIQUE NOT NULL, size INTEGER NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE, page INTEGER, text TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS research_turns(id INTEGER PRIMARY KEY, session TEXT NOT NULL, scope TEXT NOT NULL, question TEXT NOT NULL, result TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS research_session ON research_turns(session,id);
        CREATE TABLE IF NOT EXISTS saved_memory(id INTEGER PRIMARY KEY, text TEXT UNIQUE NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS queries(id INTEGER PRIMARY KEY, query TEXT NOT NULL, elapsed REAL NOT NULL, hits INTEGER NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
        ''')

def documents():
    with db() as c:
        return [dict(r) for r in c.execute('SELECT d.id,d.name,d.size,d.created,COUNT(ch.id) AS chunks FROM documents d LEFT JOIN chunks ch ON ch.document_id=d.id GROUP BY d.id ORDER BY d.created DESC')]


def setting(key, default=None):
    with db() as c:
        r=c.execute('SELECT value FROM preferences WHERE key=?',(key,)).fetchone()
        return r[0] if r else default

def set_setting(key,value):
    with db() as c: c.execute('INSERT INTO preferences(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,str(value)))
