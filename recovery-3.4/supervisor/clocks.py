"""Three independent clocks. Reads one consistent Hub snapshot. Never fetches inbox."""

from collections import defaultdict
from datetime import datetime

TEAM_STALE = 2 * 3600
FLEET_STALE = 36 * 3600
HOOK_MISSING = 45
ESCALATE = 60


def age(now, stamp):
    """Return None for missing, -1 for bad timestamps. Time is Hub UTC epoch seconds."""
    if stamp is None:
        return None
    try:
        if type(stamp) is int:
            epoch = stamp
        else:
            dt = datetime.fromisoformat(stamp)
            if dt.tzinfo is None:
                return -1
            epoch = int(dt.timestamp())
        # A scan may straddle a server clock tick. Do not count a future date as fresh.
        return now - epoch if 0 <= epoch <= now else -1
    except (TypeError, ValueError, OverflowError, OSError):
        return -1


def state(seconds, limit, good, bad, inclusive=True):
    if seconds is None:
        return "unknown"
    if seconds < 0:
        return "clock_error"
    return bad if seconds > limit or (inclusive and seconds == limit) else good


def rows(db, query, names):
    if not names:
        return ()
    marks = ",".join("?" for _ in names)
    return db.execute(query.replace("NAMES", marks), tuple(names))


def read_snapshot(db, team, fleet, now, *, beats=True):
    """Names come from the trusted roster. Dual identities belong in team only."""
    team = tuple(team)
    fleet = tuple(fleet)
    if len(set(team + fleet)) != len(team) + len(fleet):
        raise ValueError("ambiguous roster")
    polls = dict(
        rows(
            db,
            "SELECT recipient,last_poll FROM hook_poll WHERE recipient IN (NAMES)",
            team,
        )
    )
    hooks = {n: age(now, polls.get(n)) for n in team}
    pending = defaultdict(list)
    for name, seq, stamp, priority, seen in rows(
        db,
        """SELECT r.recipient,r.seq,m.ts,m.priority,r.state
        FROM recipients r JOIN messages m ON m.seq=r.seq
        WHERE r.recipient IN (NAMES) AND r.state IN ('unread','read')
        ORDER BY r.recipient,r.seq""",
        team,
    ):
        pending[name].append((seq, age(now, stamp), priority, seen))
    team_beats = (
        dict(
            rows(
                db,
                "SELECT name,last_beat_ts FROM agent_seen WHERE name IN (NAMES)",
                team,
            )
        )
        if beats
        else {}
    )
    devices = {
        n: (last, daily, confirm)
        for n, last, daily, confirm in rows(
            db,
            "SELECT name,last_seen,last_daily_ts,last_confirm_ts FROM fleet WHERE name IN (NAMES)",
            fleet,
        )
    }
    agents = {}
    for name in team:
        beat = age(now, team_beats.get(name))
        gap = hooks[name]
        backlog = pending[name]
        agents[name] = dict(
            beat_age_s=beat,
            beat=(
                state(beat, TEAM_STALE, "fresh", "stale", False)
                if beats
                else "unmeasured"
            ),
            hook_age_s=gap,
            hook=state(gap, HOOK_MISSING, "recent", "missing"),
            pending=len(backlog),
            read_unacked=sum(x[3] == "read" for x in backlog),
            urgent_due=sum(
                x[2] == "urgent" and x[1] is not None and x[1] >= ESCALATE
                for x in backlog
            ),
            oldest_pending_s=max(
                (x[1] for x in backlog if x[1] is not None and x[1] >= 0), default=None
            ),
        )
    fleet_rows = {}
    for name in fleet:
        last, daily, confirm = devices.get(name, (None, None, None))
        seen, d, c = (age(now, x) for x in (last, daily, confirm))
        outcome = "unknown"
        if d == -1 or c == -1:
            outcome = "clock_error"
        elif d is not None:
            # Second-resolution timestamps cannot order events in the same second.
            if c is None or c > d:
                outcome = "awaiting"
            elif c == d:
                outcome = "same_second"
            else:
                outcome = "observed_after_daily"
        fleet_rows[name] = dict(
            beat_age_s=seen,
            beat=state(seen, FLEET_STALE, "active", "stale"),
            daily_age_s=d,
            confirm_age_s=c,
            confirmation=outcome,
        )
    summary = dict(
        observed_at=now,
        team=agents,
        fleet=fleet_rows,
        fleet_active=sum(x["beat"] == "active" for x in fleet_rows.values()),
        fleet_stale=sum(x["beat"] == "stale" for x in fleet_rows.values()),
        fleet_unknown=sum(
            x["beat"] not in ("active", "stale") for x in fleet_rows.values()
        ),
    )
    return summary, hooks, pending
