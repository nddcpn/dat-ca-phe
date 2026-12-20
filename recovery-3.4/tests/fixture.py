from datetime import datetime, timezone
from pathlib import Path
import sqlite3

T = 2000000


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def make(db, count=2):
    db.executescript("""
    CREATE TABLE recipients(seq INTEGER,recipient TEXT,state TEXT,updated_ts TEXT,acked_at TEXT,PRIMARY KEY(seq,recipient));
    CREATE INDEX idx_recipients_state ON recipients(recipient,state);
    CREATE TABLE messages(seq INTEGER PRIMARY KEY,sender TEXT,ts TEXT,priority TEXT,reply_to INTEGER);
    CREATE TABLE hook_poll(recipient TEXT PRIMARY KEY,last_poll INTEGER);
    CREATE TABLE agent_seen(name TEXT PRIMARY KEY,last_seen TEXT,last_beat_ts TEXT);
    CREATE TABLE fleet(name TEXT PRIMARY KEY,last_seen TEXT,last_daily_ts TEXT,last_confirm_ts TEXT);
    """)
    cfg = {"agents": {}, "fleet": []}
    for i in range(count):
        name = f"sim-{i}"
        cfg["agents"][name] = dict(worker=f"w-{i}", lane="test", skills=[])
        db.execute("INSERT INTO agent_seen VALUES(?,?,?)", (name, stamp(T), stamp(T)))
        db.execute("INSERT INTO hook_poll VALUES(?,?)", (name, T))
        db.execute(
            "INSERT INTO messages VALUES(?,?,?,?,NULL)",
            (i + 1, "origin", stamp(T), "urgent"),
        )
        db.execute(
            "INSERT INTO recipients VALUES(?,?,'read',?,NULL)", (i + 1, name, stamp(T))
        )
    for j in range(15):
        name = f"fleet-{j}"
        cfg["fleet"].append(name)
        db.execute("INSERT INTO fleet VALUES(?,?,?,NULL)", (name, stamp(T), stamp(T)))
    db.commit()
    return cfg
