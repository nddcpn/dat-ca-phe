"""Virtual clock input and SQL trace counts only. No model, VM, or network."""

import json, sqlite3
from contextlib import closing
from fixture import make, T
from clocks import read_snapshot
from poll_wake import decision
from test_hooks import A, message


def wakes(backoff):
    old = {}
    actions = []
    for t in range(0, 3600, 15):
        out, old = decision(message(1), A, old, t, backoff=backoff)
        if out["wake"]:
            actions.append(t)
    return actions


def query_counts(n):
    with closing(sqlite3.connect(":memory:")) as db:
        cfg = make(db, n)
        calls = []
        db.set_trace_callback(calls.append)
        # Reproduce the two message-DB lookups per team identity from the source.
        for who in cfg["agents"]:
            db.execute(
                "SELECT last_poll FROM hook_poll WHERE recipient=?", (who,)
            ).fetchone()
            db.execute(
                """SELECT r.seq,m.ts,m.priority FROM recipients r
                     JOIN messages m ON m.seq=r.seq WHERE r.recipient=? AND r.state IN ('unread','read')
                     ORDER BY r.seq""",
                (who,),
            ).fetchall()
        old = len(calls)
        calls.clear()
        doc, _, _ = read_snapshot(db, cfg["agents"], cfg["fleet"], T)
        assert len(doc["team"]) == n and doc["fleet_active"] == 15
        return {
            "team": n,
            "old_message_selects": old,
            "new_snapshot_selects_including_beats": len(calls),
        }


if __name__ == "__main__":
    default, extended = wakes(False), wakes(True)
    print(
        json.dumps(
            dict(
                scenario="Synthetic one hour, one unchanged urgent sequence, no ACK, listener healthy, 15 s ticks",
                old_wake_requests=240,
                default_wake_requests=len(default),
                optional_wake_requests=len(extended),
                optional_seconds=extended,
                query_counts=[query_counts(n) for n in (5, 20, 100)],
            ),
            indent=2,
        )
    )
