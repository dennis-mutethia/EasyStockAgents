import os
from contextlib import contextmanager

import psycopg2
from dotenv import load_dotenv
from psycopg2.extras import RealDictCursor

load_dotenv()


class Db():
    """Thin psycopg2 wrapper. Rows come back as dicts. Every `with db.cursor()` block
    commits on success and rolls back on error, so a request can never leave a
    half-finished transaction behind on the shared database."""

    def __init__(self):
        self.database_url = os.getenv('DATABASE_URL')
        self.conn = None

    def ensure_connection(self):
        if self.conn is not None and not self.conn.closed:
            try:
                with self.conn.cursor() as cur:
                    cur.execute("SELECT 1")
                self.conn.commit()
                return
            except psycopg2.Error:
                try:
                    self.conn.close()
                except Exception:
                    pass

        self.conn = psycopg2.connect(self.database_url)
        self.conn.autocommit = False
        with self.conn.cursor() as cur:
            cur.execute("SET TIME ZONE 'Africa/Nairobi'")
        self.conn.commit()

    @contextmanager
    def cursor(self):
        cur = self.conn.cursor(cursor_factory=RealDictCursor)
        try:
            yield cur
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            cur.close()

    def one(self, query, params=()):
        with self.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchone()

    def all(self, query, params=()):
        with self.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchall()

    def run(self, query, params=()):
        """INSERT/UPDATE/DELETE. Returns the first row if the query has RETURNING, else None."""
        with self.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchone() if cur.description else None
