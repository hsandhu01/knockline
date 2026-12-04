"""Atomic finalized-event storage; unfinished in-memory windows are not durable."""
import json
import sqlite3
import time
import uuid
from pathlib import Path

from .analysis import analyze
from .core import sample_digest

MAX_EVENTS = 1000


class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, metadata TEXT NOT NULL, stats TEXT, status TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(session_id TEXT NOT NULL, number INTEGER NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY(session_id, number), FOREIGN KEY(session_id) REFERENCES sessions(id));
        """)
        self.db.execute("PRAGMA foreign_keys=ON")

    def start(self, title, source, policy, session_id=None):
        sid = session_id or uuid.uuid4().hex
        metadata = {"id": sid, "title": title, "source": source, "policy": policy.json(), "started_unix_s": time.time()}
        with self.db:
            self.db.execute("INSERT INTO sessions VALUES(?,?,NULL,'recording')", (sid, json.dumps(metadata, allow_nan=False)))
        return sid

    def put(self, sid, event):
        if sample_digest(event["samples"]) != event["sha256"]:
            raise ValueError("Capture checksum mismatch")
        body = json.dumps(event, separators=(",", ":"), allow_nan=False)
        with self.db:
            row = self.db.execute("SELECT status FROM sessions WHERE id=?", (sid,)).fetchone()
            if not row or row[0] != "recording":
                raise ValueError("Recording session required")
            if self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0] >= MAX_EVENTS:
                raise ValueError("Event capacity reached; no old capture was evicted")
            self.db.execute("INSERT INTO events VALUES(?,?,?)", (sid, event["number"], body))

    def finish(self, sid, stats, status="complete"):
        if status not in ("complete", "interrupted", "failed"):
            raise ValueError("Invalid session status")
        with self.db:
            cursor = self.db.execute("UPDATE sessions SET stats=?,status=? WHERE id=? AND status='recording'", (json.dumps(stats, allow_nan=False), status, sid))
            if cursor.rowcount != 1:
                raise ValueError("Active session required")

    def export(self, sid):
        result = self.db.execute("SELECT metadata,stats,status FROM sessions WHERE id=?", (sid,)).fetchone()
        if not result:
            raise ValueError("Unknown recording")
        metadata, stats, status = result
        session = json.loads(metadata)
        events = []
        for (body,) in self.db.execute("SELECT body FROM events WHERE session_id=? ORDER BY number", (sid,)):
            event = json.loads(body)
            if sample_digest(event["samples"]) != event["sha256"]:
                raise ValueError("Stored capture checksum mismatch")
            event["analysis"] = analyze(event, session["policy"]["rate_hz"])
            events.append(event)
        session.update({"status": status, "stats": json.loads(stats) if stats else None, "events": events})
        return {"schema": "knockline-session-v1", "session": session}

    def close(self):
        self.db.close()
