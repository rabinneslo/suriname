import json
import time
import psycopg
from .config import DATABASE_URL


def connect(autocommit: bool = False, retries: int = 60) -> psycopg.Connection:
    """Connect, waiting for the database container to come up."""
    for i in range(retries):
        try:
            return psycopg.connect(DATABASE_URL, autocommit=autocommit)
        except psycopg.OperationalError:
            if i == retries - 1:
                raise
            time.sleep(1)


def notify(cur, channel: str, payload: dict) -> None:
    cur.execute('SELECT pg_notify(%s, %s)', (channel, json.dumps(payload, separators=(',', ':'))))
