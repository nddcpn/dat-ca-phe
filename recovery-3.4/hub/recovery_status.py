"""Optional private Hub extension. Authenticated health metadata only."""

import re
import time
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_recovery (
    serial INTEGER PRIMARY KEY AUTOINCREMENT, op TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL, role TEXT NOT NULL, started INTEGER NOT NULL,
    updated INTEGER NOT NULL, state TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT -1
);
CREATE INDEX IF NOT EXISTS recovery_latest ON agent_recovery(name,serial);
CREATE TABLE IF NOT EXISTS recovery_history(
    id INTEGER PRIMARY KEY AUTOINCREMENT, op TEXT NOT NULL,
    prior TEXT, state TEXT NOT NULL, at INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS recovery_history_no_delete BEFORE DELETE ON recovery_history
BEGIN SELECT RAISE(ABORT,'append only'); END;
CREATE TRIGGER IF NOT EXISTS recovery_history_no_update BEFORE UPDATE ON recovery_history
BEGIN SELECT RAISE(ABORT,'append only'); END;
"""


def install(hub, roster, team):
    """Call explicitly after identity registry initialization on the isolated copy."""
    if not roster or not isinstance(roster, dict):
        raise ValueError("empty roster")
    for name, role in roster.items():
        if not re.fullmatch("[A-Za-z0-9_-]{1,64}", name) or not (
            (role == "team" and name in team)
            or (role == "fleet" and name in hub.fleet_names and name not in team)
        ):
            raise ValueError("invalid roster")
    with hub.lock:
        hub.db.executescript(SCHEMA)
        hub.recovery_roles = roster.copy()


def stamp(text):
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is not None:
            return int(dt.timestamp())
    except (ValueError, TypeError, OSError, OverflowError):
        pass
    return -1


def handle(hub, who, peer, data, team):
    if not getattr(hub, "recovery_roles", None):
        return 404, {"error": "disabled"}
    if not isinstance(data, dict) or set(data) != {
        "name",
        "role",
        "op",
        "phase",
        "revision",
        "review",
    }:
        return 400, {"error": "request"}
    op, phase, rev, review = [data[k] for k in ("op", "phase", "revision", "review")]
    if (
        not isinstance(op, str)
        or not re.fullmatch("[0-9a-f]{32}", op)
        or type(rev) is not int
        or not 0 <= rev < 2**63
        or type(review) is not bool
        or phase not in ("begin", "check", "blocked", "confirm")
    ):
        return 400, {"error": "request"}
    with hub.lock, hub.db:
        role = hub.recovery_roles.get(who)
        # Recheck the current source mapping under the Hub lock. Never trust a body identity.
        authoritative = hub.fleet_by_ip.get(peer, {}).get(
            "name", hub.allowlist.get(peer)
        )
        if (
            not role
            or who != authoritative
            or who != data["name"]
            or data["role"] != role
            or (role == "team" and who not in team)
            or (
                role == "fleet"
                and (
                    who in team
                    or who not in hub.fleet_names
                    or hub.fleet_by_ip.get(peer, {}).get("name") != who
                )
            )
        ):
            return 403, {"error": "denied"}
        db = hub.db
        db.execute("BEGIN IMMEDIATE")
        now = int(time.time())
        last = db.execute(
            "SELECT op,started,state,revision,role FROM agent_recovery WHERE name=? ORDER BY serial DESC LIMIT 1",
            (who,),
        ).fetchone()
        if last and last[4] != role:
            return 409, {"error": "identity_changed"}
        if not last or last[0] != op:
            if (
                phase != "begin"
                or db.execute(
                    "SELECT 1 FROM agent_recovery WHERE op=?", (op,)
                ).fetchone()
            ):
                return 409, {"error": "stale_attempt"}
            # Keep the highest accepted checkpoint revision across a crash mid-recovery.
            floor = last[3] if last else -1
            db.execute(
                "INSERT INTO agent_recovery(op,name,role,started,updated,state,revision) VALUES(?,?,?,?,?,'recovering',?)",
                (op, who, role, now, now, floor),
            )
            db.execute(
                "INSERT INTO recovery_history(op,prior,state,at) VALUES(?,NULL,'recovering',?)",
                (op, now),
            )
            last = (op, now, "recovering", floor, role)
        _, start, old, floor, _ = last
        target = old
        recorded = floor
        if phase == "blocked":
            target = "blocked"
        elif phase != "begin":
            if rev < floor:
                target = "blocked"
            elif phase == "confirm" and (
                role != "fleet" or old not in ("waiting", "ready", "review")
            ):
                return 409, {"error": "not_waiting"}
            else:
                if role == "team":
                    a = db.execute(
                        "SELECT last_beat_ts FROM agent_seen WHERE name=?", (who,)
                    ).fetchone()
                    b = db.execute(
                        "SELECT last_poll FROM hook_poll WHERE recipient=?", (who,)
                    ).fetchone()
                    # A heartbeat and a dedicated hook poll are independent evidence.
                    if (
                        not a
                        or not b
                        or not start <= stamp(a[0]) <= now
                        or not start <= b[0] <= now
                    ):
                        return 409, {"error": "missing_contact"}
                    review = (
                        review
                        or db.execute(
                            "SELECT 1 FROM recipients WHERE recipient=? AND state='acked' LIMIT 1",
                            (who,),
                        ).fetchone()
                        is not None
                    )
                    target = "review" if review else "ready"
                else:
                    a = db.execute(
                        "SELECT last_daily_ts,last_confirm_ts FROM fleet WHERE name=?",
                        (who,),
                    ).fetchone()
                    if not a or not start <= stamp(a[0]) <= now:
                        return 409, {"error": "missing_daily"}
                    confirmed = stamp(a[0]) < stamp(a[1]) <= now
                    if phase == "confirm" and not confirmed:
                        return 409, {"error": "missing_confirmation"}
                    target = (
                        "review" if review else ("ready" if confirmed else "waiting")
                    )
                # Review cannot be cleared by retrying a check in this attempt.
                if old == "review":
                    target = "review"
                recorded = rev
        if target != old or recorded != floor:
            db.execute(
                "UPDATE agent_recovery SET state=?,updated=?,revision=? WHERE op=?",
                (target, now, recorded, op),
            )
            if target != old:
                db.execute(
                    "INSERT INTO recovery_history(op,prior,state,at) VALUES(?,?,?,?)",
                    (op, old, target, now),
                )
        return 200, dict(
            name=who, role=role, op=op, state=target, revision=recorded, started=start
        )


def route(handler, hub, who, team):
    raw = handler.headers.get("Content-Length", "")
    if (
        handler.headers.get("Transfer-Encoding") is not None
        or not raw.isascii()
        or not raw.isdigit()
        or len(raw) > 4
        or not 0 < int(raw) <= 1024
    ):
        handler.close_connection = True
        return handler._reply(400, {"error": "length"})
    result = handle(hub, who, handler.client_address[0], handler._read_json(), team)
    return handler._reply(*result)
