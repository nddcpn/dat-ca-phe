"""One scan on a trusted host. Hub connections are read-only. No job mutation."""

import argparse, json, os, re, sqlite3, time, uuid
from contextlib import closing, ExitStack
from clocks import read_snapshot, ESCALATE, HOOK_MISSING
from pathlib import Path
import fleet_watch, recovery_watch

SCHEMA = """
CREATE TABLE IF NOT EXISTS monitor(agent TEXT PRIMARY KEY,first_seen INTEGER);
CREATE TABLE IF NOT EXISTS active(id TEXT PRIMARY KEY, payload TEXT, emitted INTEGER);
CREATE TABLE IF NOT EXISTS notices(
 event_id TEXT PRIMARY KEY, incident TEXT, phase TEXT, created INTEGER, payload TEXT,
 closed INTEGER, receipt TEXT);
CREATE INDEX IF NOT EXISTS by_incident ON notices(incident,closed);
"""


def identity(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("invalid canonical agent")
    return value


def read_db(p):
    db = sqlite3.connect(
        Path(p).resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=3
    )
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def validate(config):
    names = config["agents"]
    if not isinstance(names, dict) or not names:
        raise ValueError("agents required")
    for name, options in names.items():
        identity(name)
        identity(options["worker"])
        identity(options["lane"])
        for skill in options["skills"]:
            identity(skill)
        if not isinstance(options["skills"], list):
            raise ValueError("invalid skills")
    if len({x["worker"] for x in names.values()}) != len(names):
        raise ValueError("ambiguous worker")
    seen = set()
    for x in config.get("bindings", []):
        if x["recipient"] not in names:
            raise ValueError("unknown recipient")
        identity(x["skill"])
        for field in ("seq", "job_id"):
            v = x[field]
            if type(v) != int or not 0 < v < 2**63 or (field, v) in seen:
                raise ValueError("invalid or duplicate binding")
            seen.add((field, v))
    fleet = config.get("fleet", [])
    if not isinstance(fleet, list) or len(fleet) != len(set(fleet)):
        raise ValueError("invalid fleet roster")
    for f in fleet:
        if identity(f) in names:
            raise ValueError("team/fleet overlap")
    for key, parent in (("watch_fleet", "fleet"), ("pulse_agents", "watch_fleet")):
        values = config.get(key, [])
        if (
            not isinstance(values, list)
            or any(identity(n) not in config.get(parent, []) for n in values)
            or len(values) != len(set(values))
        ):
            raise ValueError("invalid monitored subset")
    recovery = config.get("recovery_agents", [])
    if (
        not isinstance(recovery, list)
        or len(recovery) != len(set(recovery))
        or any(n not in names and n not in fleet for n in recovery)
    ):
        raise ValueError("invalid recovery roster")
    return names


def candidate(db, names, b, gaps):
    # Explicit operator bindings only. No job ID extraction from chat or wake text.
    if (
        db is None
        or b.get("owner_review_allowed") is not True
        or b.get("sensitive") is not False
    ):
        return None
    source = names[b["recipient"]]
    if b["skill"] not in source["skills"]:
        return None
    jid = b["job_id"]
    job = db.execute(
        """SELECT 1 FROM jobs WHERE id=? AND agent=? AND state='queued'
          AND fence IS NULL AND expires IS NULL AND result IS NULL
          AND NOT EXISTS(SELECT 1 FROM audit WHERE action='claim' AND subject=?)""",
        (jid, source["worker"], str(jid)),
    ).fetchone()
    if not job:
        return None
    # Unknown guard state, old Hub without epoch, active hold or stop = no offer.
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='c1_control'"
    ).fetchone():
        return None
    guard = db.execute(
        "SELECT epoch,held,stop_id FROM c1_control WHERE singleton=1"
    ).fetchone()
    if (
        not guard
        or guard[1] != 0
        or guard[2] is not None
        or type(guard[0]) != int
        or guard[0] < 0
    ):
        return None
    if (
        guard[0]
        != db.execute("SELECT coalesce(max(epoch),0) FROM c1_audit").fetchone()[0]
    ):
        return None
    if db.execute(
        "SELECT 1 FROM jobs WHERE agent=? AND state IN ('active','stopping','review')",
        (source["worker"],),
    ).fetchone():
        return None
    if not db.execute(
        "SELECT 1 FROM agents WHERE name=? AND paused=0 AND keyhash IS NOT NULL",
        (source["worker"],),
    ).fetchone():
        return None
    for name, d in sorted(names.items()):
        if (
            name == b["recipient"]
            or d["lane"] != source["lane"]
            or b["skill"] not in d["skills"]
        ):
            continue
        if gaps[name] is None or not 0 <= gaps[name] < 45:
            continue
        worker = d["worker"]
        if db.execute(
            """SELECT 1 FROM agents WHERE name=? AND paused=0 AND keyhash IS NOT NULL
           AND NOT EXISTS(SELECT 1 FROM jobs WHERE agent=? AND state IN
           ('queued','active','stopping','review','approval'))""",
            (worker, worker),
        ).fetchone():
            return dict(job_id=jid, backup=name, epoch=guard[0])
    return None


def evaluate(msg, job, local, cfg, now):
    names = validate(cfg)
    out = {}
    enabled = "fleet" in cfg
    try:
        snapshot, gaps, pending = read_snapshot(
            msg, names, cfg.get("fleet", []), now, beats=enabled
        )
    except sqlite3.OperationalError:
        if not enabled:
            raise
        # Missing optional beat schema must never suppress urgent ACK checks.
        snapshot, gaps, pending = read_snapshot(msg, names, [], now, beats=False)
        out["system/beat_source_unavailable"] = dict(kind="beat_source_unavailable")
        # Preserve known issues until a valid sample supersedes them.
        for k, payload in local.execute("SELECT id,payload FROM active"):
            kind = json.loads(payload)["kind"]
            if kind.startswith(
                ("team_beat_", "fleet_beat_", "confirmation_clock_error")
            ):
                out[k] = json.loads(payload)
    local.executemany(
        "INSERT OR IGNORE INTO monitor VALUES(?,?)", [(name, now) for name in names]
    )
    unseen = {
        name: now - first
        for name, first in local.execute("SELECT agent,first_seen FROM monitor")
    }
    for group in ("team", "fleet"):
        for agent, status in snapshot[group].items():
            if status["beat"] in ("stale", "clock_error", "unknown"):
                kind = group + "_beat_" + status["beat"]
                out[f"{agent}/{kind}/0"] = dict(agent=agent, kind=kind)
            if status.get("confirmation") == "clock_error":
                out[f"{agent}/confirmation_clock_error/0"] = dict(
                    agent=agent, kind="confirmation_clock_error"
                )
    fleet_watch.alerts(msg, local, cfg, snapshot, out, now)
    recovery_watch.alerts(msg, local, cfg, snapshot, out, now)
    bindings = {(b["recipient"], b["seq"]): b for b in cfg.get("bindings", [])}
    for name in names:
        gap = gaps[name] if gaps[name] is not None else unseen[name]

        def emit(kind, **extra):
            ident = f"{name}/{kind}/{extra.get('seq',0)}"
            out[ident] = dict(agent=name, kind=kind, **extra)

        if gap < 0:
            emit("clock_error")
        if gap >= HOOK_MISSING:
            emit("no_hook_contact")
        if gap >= ESCALATE:
            emit("operator_needed")
        # ACK checks are independent of any missing or malformed hook timestamp.
        for seq, age, priority, _ in pending[name]:
            if age is None or age < 0:
                emit("clock_error", seq=seq)
                continue
            if age >= (30 if priority == "urgent" else 60):
                emit("unacknowledged", seq=seq)
            if priority == "urgent" and age >= ESCALATE:
                # One receipt per role. No automatic messaging or transfer.
                for role in ("operations", "lead"):
                    emit("urgent_escalation_" + role, seq=seq, destination_role=role)
            if age < 120 or gap < 120:
                continue
            binding = bindings.get((name, seq))
            offer = candidate(job, names, binding, gaps) if binding else None
            if offer:
                emit("owner_review_only", seq=seq, **offer)
            else:
                emit("investigate_only", seq=seq)
    return out


def scan(message_db, agent_db, state_db, config, now=None):
    sources = [Path(x) for x in (message_db, agent_db) if x]
    state_path = Path(state_db)
    if any(
        state_path.resolve() == p.resolve()
        or (state_path.exists() and state_path.samefile(p))
        for p in sources
    ):
        raise ValueError("use separate supervisor state")
    with ExitStack() as stack:
        local = stack.enter_context(closing(sqlite3.connect(state_path, timeout=5)))
        local.executescript(SCHEMA)
        local.execute("BEGIN IMMEDIATE")
        msg = stack.enter_context(closing(read_db(message_db)))
        msg.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        now = int(time.time() if now is None else now)
        try:
            job = stack.enter_context(closing(read_db(agent_db))) if agent_db else None
            alerts = evaluate(msg, job, local, config, now)
        except (sqlite3.Error, OSError):
            if not agent_db:
                raise
            alerts = evaluate(msg, None, local, config, now)
            alerts["system/no_job_evidence"] = dict(kind="job_evidence_unavailable")
        old = {
            i: (json.loads(p), t) for i, p, t in local.execute("SELECT * FROM active")
        }

        def event(k, phase, data):
            local.execute(
                "INSERT INTO notices VALUES(?,?,?,?,?,NULL,NULL)",
                (str(uuid.uuid4()), k, phase, now, json.dumps(data, sort_keys=True)),
            )

        for k, (data, t) in old.items():
            if alerts.get(k) != data:
                local.execute(
                    "UPDATE notices SET closed=? WHERE incident=? AND closed IS NULL",
                    (now, k),
                )
                local.execute("DELETE FROM active WHERE id=?", (k,))
                event(k, "withdrawn", data)
        for k, data in alerts.items():
            if k not in old or old[k][0] != data:
                local.execute(
                    "UPDATE notices SET closed=? WHERE incident=? AND closed IS NULL",
                    (now, k),
                )
                event(k, "open", data)
            elif now - old[k][1] >= (3600 if k.startswith("watch/") else 300):
                if local.execute(
                    "SELECT 1 FROM notices WHERE incident=? AND closed IS NULL AND receipt IS NULL",
                    (k,),
                ).fetchone():
                    continue
                event(k, "repeat", data)
            else:
                continue
            local.execute(
                "INSERT OR REPLACE INTO active VALUES(?,?,?)",
                (k, json.dumps(data), now),
            )
        local.commit()
        return [
            dict(event_id=i, phase=p, created=t, **json.loads(v))
            for i, p, t, v in local.execute(
                """SELECT event_id,phase,created,payload FROM notices
                   WHERE closed IS NULL AND receipt IS NULL ORDER BY created,rowid"""
            )
        ]


def confirm_notice(state_db, event_id, receipt):
    """Trusted notifier calls this only after a downstream receipt. Never ACKs Hub chat."""
    if not isinstance(receipt, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,80}", receipt
    ):
        raise ValueError("opaque reference required")
    with closing(
        sqlite3.connect(
            Path(state_db).resolve(strict=True).as_uri() + "?mode=rw", uri=True
        )
    ) as db, db:
        changed = db.execute(
            "UPDATE notices SET receipt=? WHERE event_id=? AND closed IS NULL AND receipt IS NULL",
            (receipt, event_id),
        ).rowcount
        if (
            not changed
            and not db.execute(
                "SELECT 1 FROM notices WHERE event_id=? AND receipt=?",
                (event_id, receipt),
            ).fetchone()
        ):
            raise ValueError("unknown, superseded or conflicting receipt")


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser()
    p.add_argument("message_db")
    p.add_argument("state_db")
    p.add_argument("config")
    p.add_argument("--agent-db")
    args = p.parse_args()
    cfg = json.loads(Path(args.config).read_text())
    for notice in scan(args.message_db, args.agent_db, args.state_db, cfg):
        print(json.dumps(notice, sort_keys=True), flush=True)
