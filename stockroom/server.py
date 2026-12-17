"""Local stock reservation API. One SQLite transaction per request."""
import json
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = "stock.sqlite3"


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def initialize(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS stock(
                sku TEXT PRIMARY KEY, available INTEGER NOT NULL CHECK(available >= 0)
            );
            CREATE TABLE IF NOT EXISTS holds(
                id TEXT PRIMARY KEY, sku TEXT NOT NULL REFERENCES stock(sku),
                qty INTEGER NOT NULL CHECK(qty > 0),
                state TEXT NOT NULL CHECK(state IN ('held','released','sold'))
            );
            INSERT OR IGNORE INTO stock VALUES ('A-01', 10), ('B-02', 3);
        """)


def transact(path, action, data):
    if not isinstance(data, dict):
        raise Problem(400, "expected object")
    key = data.get("id")
    if action != "stock" and (not isinstance(key, str) or not re.fullmatch(r"[\w-]{1,64}", key)):
        raise Problem(400, "invalid id")
    with closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        if action == "stock":
            return [dict(row) for row in db.execute("SELECT * FROM stock ORDER BY sku")]
        # Acquire the writer lock before checking the idempotency key.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM holds WHERE id=?", (key,)).fetchone()
        if action == "hold":
            sku, qty = data.get("sku"), data.get("qty")
            if not isinstance(sku, str) or type(qty) is not int or not 1 <= qty <= 10**9:
                raise Problem(400, "invalid sku or qty")
            if row:
                if (row["sku"], row["qty"]) != (sku, qty):
                    raise Problem(409, "id already used")
                return dict(row)
            changed = db.execute(
                "UPDATE stock SET available=available-? WHERE sku=? AND available>=?",
                (qty, sku, qty))
            if not changed.rowcount:
                raise Problem(409, "unknown sku or insufficient stock")
            db.execute("INSERT INTO holds VALUES (?,?,?,'held')", (key, sku, qty))
        else:
            if not row:
                raise Problem(404, "unknown hold")
            target = {"release": "released", "sell": "sold"}[action]
            if row["state"] == target:
                return dict(row)
            if row["state"] != "held":
                raise Problem(409, "hold already closed")
            if action == "release":
                db.execute("UPDATE stock SET available=available+? WHERE sku=?",
                           (row["qty"], row["sku"]))
            db.execute("UPDATE holds SET state=? WHERE id=?", (target, key))
        return dict(db.execute("SELECT * FROM holds WHERE id=?", (key,)).fetchone())


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/stock":
            return self.reply(404, {"error": "unknown route"})
        self.reply(200, transact(DB, "stock", {}))

    def do_POST(self):
        if self.path not in ("/hold", "/sell", "/release"):
            return self.reply(404, {"error": "unknown route"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "expected application/json"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 4096:
                raise Problem(400, "expected 1..4096 bytes")
            data = json.loads(self.rfile.read(size))
            self.reply(200, transact(DB, self.path[1:], data))
        except (ValueError, RecursionError):
            self.reply(400, {"error": "invalid request"})
        except Problem as exc:
            self.reply(exc.status, {"error": str(exc)})
        except sqlite3.OperationalError:
            self.reply(503, {"error": "storage unavailable"})


if __name__ == "__main__":
    initialize(DB)
    print("Stockroom → http://127.0.0.1:8080/stock")
    ThreadingHTTPServer(("127.0.0.1", 8080), Handler).serve_forever()
