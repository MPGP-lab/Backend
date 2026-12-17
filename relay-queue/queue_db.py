"""Durable job queue for processes sharing a local SQLite database."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager, closing


class Conflict(Exception):
    pass


class Queue:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock
        with closing(sqlite3.connect(path, timeout=10)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                    priority INTEGER NOT NULL, max_tries INTEGER NOT NULL,
                    attempts INTEGER DEFAULT 0, ready REAL NOT NULL,
                    state TEXT DEFAULT 'queued' CHECK(state IN
                        ('queued','running','done','dead')),
                    token TEXT, expires REAL, result TEXT, error TEXT
                );
                CREATE INDEX IF NOT EXISTS ready_jobs ON jobs(state,ready);
                CREATE INDEX IF NOT EXISTS leases ON jobs(state,expires);
                CREATE TABLE IF NOT EXISTS events(
                    seq INTEGER PRIMARY KEY, job TEXT, at REAL,
                    state TEXT, attempt INTEGER, detail TEXT
                );
                CREATE INDEX IF NOT EXISTS history ON events(job,seq);
            """)

    @contextmanager
    def transaction(self, write=True):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db, self.clock()

    @staticmethod
    def record(db, key, now, detail=None):
        db.execute("""INSERT INTO events(job,at,state,attempt,detail)
                      SELECT id,?,state,attempts,? FROM jobs WHERE id=?""",
                   (now, detail, key))

    def submit(self, key, payload, priority=0, tries=3):
        if not isinstance(key, str) or not 1 <= len(key.strip()) <= 100:
            raise ValueError("invalid key")
        if type(tries) is not int or not 1 <= tries <= 10:
            raise ValueError("tries must be 1..10")
        if type(priority) is not int or not -100 <= priority <= 100:
            raise ValueError("priority must be -100..100")
        body = json.dumps(payload, sort_keys=True, allow_nan=False)
        with self.transaction() as (db, now):
            old = db.execute("SELECT payload,priority,max_tries FROM jobs WHERE id=?",
                             (key,)).fetchone()
            if old:
                if tuple(old) != (body, priority, tries):
                    raise Conflict("key already assigned to another request")
                return False
            db.execute("""INSERT INTO jobs(id,payload,priority,max_tries,ready)
                          VALUES(?,?,?,?,?)""", (key, body, priority, tries, now))
            self.record(db, key, now)
            return True

    def retry(self, db, row, now, error):
        terminal = row["attempts"] >= row["max_tries"]
        delay = min(300, 2 ** (row["attempts"] - 1))
        db.execute("""UPDATE jobs SET state=?,ready=?,error=?,token=NULL,expires=NULL
                      WHERE id=?""", ("dead" if terminal else "queued",
                                      now + delay, error, row["id"]))
        self.record(db, row["id"], now, error)

    def claim(self, lease=30):
        if type(lease) is not int or not 1 <= lease <= 3600:
            raise ValueError("lease must be 1..3600 seconds")
        with self.transaction() as (db, now):
            stale = db.execute("""SELECT * FROM jobs WHERE state='running'
                                  AND expires<=? LIMIT 100""", (now,)).fetchall()
            for row in stale:
                self.retry(db, row, now, "lease expired")
            row = db.execute("""SELECT id,payload FROM jobs
                                WHERE state='queued' AND ready<=?
                                ORDER BY priority DESC,ready,rowid LIMIT 1""",
                             (now,)).fetchone()
            if not row:
                return None
            token = uuid.uuid4().hex
            db.execute("""UPDATE jobs SET state='running',attempts=attempts+1,
                          token=?,expires=? WHERE id=?""", (token, now + lease, row["id"]))
            self.record(db, row["id"], now)
            return row["id"], token, json.loads(row["payload"])

    def finish(self, key, token, result=None, *, error=None):
        with self.transaction() as (db, now):
            row = db.execute("""SELECT * FROM jobs WHERE id=? AND token=?
                                AND state='running' AND expires>?""",
                             (key, token, now)).fetchone()
            if not row:
                raise Conflict("lease lost")
            if error is not None:
                self.retry(db, row, now, str(error)[:500])
                return
            db.execute("""UPDATE jobs SET state='done',result=?,token=NULL,
                          expires=NULL,error=NULL WHERE id=?""",
                       (json.dumps(result, allow_nan=False), key))
            self.record(db, key, now)

    def inspect(self, key):
        with self.transaction(False) as (db, _):
            row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
            if not row:
                raise KeyError(key)
            job = dict(row)
            del job["token"]
            for field in ("payload", "result"):
                if job[field] is not None:
                    job[field] = json.loads(job[field])
            job["events"] = [dict(r) for r in db.execute(
                "SELECT at,state,attempt,detail FROM events WHERE job=? ORDER BY seq", (key,))]
            return job
