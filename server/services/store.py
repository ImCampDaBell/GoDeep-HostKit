"""Tiny SQLite-backed document store.

Every collection (accounts, globals, bundles, containers, bases, ...) is a
(collection, id) -> JSON document row. That keeps the kit dependency-free
(stdlib sqlite3 only) while still allowing the editor and the game handlers to
share the same data. All access goes through one Store instance guarded by a
re-entrant lock; FastAPI runs handlers in a thread pool, so a lock is required.
"""
import json
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional


class Store:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS docs ("
            " collection TEXT NOT NULL,"
            " id TEXT NOT NULL,"
            " data TEXT NOT NULL,"
            " updated REAL NOT NULL,"
            " PRIMARY KEY (collection, id))"
        )
        self._db.commit()

    # ---- raw document access -------------------------------------------------
    def get(self, collection: str, doc_id: str, default: Any = None) -> Any:
        with self._lock:
            row = self._db.execute(
                "SELECT data FROM docs WHERE collection=? AND id=?", (collection, str(doc_id))
            ).fetchone()
        if not row:
            return default
        try:
            return json.loads(row[0])
        except Exception:
            return default

    def exists(self, collection: str, doc_id: str) -> bool:
        with self._lock:
            row = self._db.execute(
                "SELECT 1 FROM docs WHERE collection=? AND id=?", (collection, str(doc_id))
            ).fetchone()
        return row is not None

    def put(self, collection: str, doc_id: str, doc: Any) -> None:
        data = json.dumps(doc, separators=(",", ":"), ensure_ascii=False)
        with self._lock:
            self._db.execute(
                "INSERT INTO docs(collection,id,data,updated) VALUES(?,?,?,?) "
                "ON CONFLICT(collection,id) DO UPDATE SET data=excluded.data, updated=excluded.updated",
                (collection, str(doc_id), data, time.time()),
            )
            self._db.commit()

    def delete(self, collection: str, doc_id: str) -> bool:
        with self._lock:
            cur = self._db.execute(
                "DELETE FROM docs WHERE collection=? AND id=?", (collection, str(doc_id))
            )
            self._db.commit()
            return cur.rowcount > 0

    def ids(self, collection: str) -> List[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id FROM docs WHERE collection=? ORDER BY id", (collection,)
            ).fetchall()
        return [r[0] for r in rows]

    def all(self, collection: str) -> Dict[str, Any]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, data FROM docs WHERE collection=? ORDER BY id", (collection,)
            ).fetchall()
        out = {}
        for k, data in rows:
            try:
                out[k] = json.loads(data)
            except Exception:
                pass
        return out

    def filter(self, collection: str, pred: Callable[[str, Any], bool]) -> Dict[str, Any]:
        return {k: v for k, v in self.all(collection).items() if pred(k, v)}

    def count(self, collection: str) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*) FROM docs WHERE collection=?", (collection,)
            ).fetchone()
        return int(row[0]) if row else 0

    # ---- ordered event log (editor's Log tab) ----------------------------------
    def log(self, category: str, message: str, detail: Any = None) -> None:
        entry = {"ts": time.time(), "category": category, "message": str(message)[:500]}
        if detail is not None:
            try:
                entry["detail"] = json.dumps(detail, ensure_ascii=False)[:2000]
            except Exception:
                entry["detail"] = str(detail)[:2000]
        with self._lock:
            self._db.execute(
                "INSERT INTO logs(ts, category, message, detail) VALUES(?,?,?,?)",
                (entry["ts"], entry["category"], entry["message"], entry.get("detail", "")),
            )
            # keep the log bounded so the DB does not grow forever
            self._db.execute("DELETE FROM logs WHERE id < (SELECT MAX(id) FROM logs) - 4000")
            self._db.commit()

    def logs(self, limit: int = 200, category: str = "") -> List[dict]:
        with self._lock:
            if category:
                rows = self._db.execute(
                    "SELECT ts, category, message, detail FROM logs WHERE category=? ORDER BY id DESC LIMIT ?",
                    (category, int(limit)),
                ).fetchall()
            else:
                rows = self._db.execute(
                    "SELECT ts, category, message, detail FROM logs ORDER BY id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [
            {"ts": r[0], "category": r[1], "message": r[2], "detail": r[3] or ""}
            for r in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._db.close()


def init_schema(store: Store) -> None:
    """Adds the logs table (docs table is created in Store.__init__)."""
    with store._lock:
        store._db.execute(
            "CREATE TABLE IF NOT EXISTS logs ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " ts REAL NOT NULL, category TEXT NOT NULL, message TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '')"
        )
        store._db.execute("CREATE INDEX IF NOT EXISTS idx_logs_cat ON logs(category, id)")
        store._db.commit()
