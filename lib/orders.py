"""Persistent delivery claims. A restarted worker must never send a second key."""
import sqlite3
from contextlib import closing
from pathlib import Path

DATABASE = Path(__file__).resolve().parents[1] / 'db' / 'deliveries.sqlite3'


def claim(seller_id: str, deal_id: str) -> bool:
    DATABASE.parent.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(DATABASE, timeout=15)) as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS deliveries (
                seller TEXT NOT NULL, deal TEXT NOT NULL, status TEXT NOT NULL,
                PRIMARY KEY (seller, deal)
            )
        """)
        row = conn.execute(
            "INSERT OR IGNORE INTO deliveries VALUES (?, ?, 'started')", (seller_id, deal_id)
        )
        return row.rowcount == 1


def finish(seller_id: str, deal_id: str, status: str) -> None:
    with closing(sqlite3.connect(DATABASE, timeout=15)) as conn, conn:
        conn.execute("UPDATE deliveries SET status=? WHERE seller=? AND deal=?", (status, seller_id, deal_id))
