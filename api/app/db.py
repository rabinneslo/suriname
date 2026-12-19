import os
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DATABASE_URL = os.environ.get('DATABASE_URL', 'postgresql://sim:sim@localhost:5432/sim')
pool = ConnectionPool(DATABASE_URL, min_size=1, max_size=int(os.environ.get('DB_POOL_MAX', '10')), open=False,
                      kwargs={'row_factory': dict_row})


def fetch_all(sql: str, params=()) -> list[dict]:
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


def fetch_one(sql: str, params=()) -> dict | None:
    with pool.connection() as conn:
        return conn.execute(sql, params).fetchone()
