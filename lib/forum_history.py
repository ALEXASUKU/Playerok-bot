import sqlite3
from contextlib import closing
from pathlib import Path


DATABASE = Path(__file__).resolve().parents[1] / 'db' / 'forum_history.sqlite3'


def _connect():
    DATABASE.parent.mkdir(exist_ok=True, parents=True)
    conn = sqlite3.connect(DATABASE, timeout=5)
    conn.execute('CREATE TABLE IF NOT EXISTS shown ('
                 'group_id INTEGER NOT NULL, topic_id INTEGER NOT NULL, message_id TEXT NOT NULL, '
                 'PRIMARY KEY (group_id, topic_id, message_id))')
    return conn


def contains(group_id: int, topic_id: int, message_id: str) -> bool:
    with closing(_connect()) as conn:
        return conn.execute('SELECT 1 FROM shown WHERE group_id=? AND topic_id=? AND message_id=?',
                            (group_id, topic_id, message_id)).fetchone() is not None


def record(group_id: int, topic_id: int, *message_ids: str) -> None:
    if not message_ids:
        return
    with closing(_connect()) as conn, conn:
        conn.executemany('INSERT OR IGNORE INTO shown VALUES (?, ?, ?)',
                         ((group_id, topic_id, mid) for mid in message_ids if mid))
