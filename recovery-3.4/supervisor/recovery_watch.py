"""Display latest recovery verdict as history, independent of current contact."""

import json, sqlite3
from clocks import rows


def annotate(db, cfg, doc, now):
    roster = cfg.get("recovery_agents", [])
    if not roster:
        return {}
    try:
        data = {
            n: (role, start, at, state, rev)
            for n, role, start, at, state, rev in rows(
                db,
                """SELECT name,role,started,updated,state,revision FROM agent_recovery
            WHERE serial IN (SELECT MAX(serial) FROM agent_recovery WHERE name IN (NAMES) GROUP BY name)""",
                roster,
            )
        }
    except sqlite3.OperationalError:
        doc["recovery_source"] = "unavailable"
        return None
    doc["recovery_source"] = "available"
    warnings = {}
    for n in roster:
        role = "team" if n in cfg["agents"] else "fleet"
        row = doc[role][n]
        if n not in data:
            row["last_recovery"] = dict(state="unseen")
            warnings[n] = "unseen"
            continue
        recorded, start, at, state, rev = data[n]
        if recorded != role or not 0 <= start <= at <= now:
            state = "invalid"
        row["last_recovery"] = dict(
            state=state, started=start, updated=at, revision=rev if rev >= 0 else None
        )
        if state in ("blocked", "review", "invalid"):
            warnings[n] = state
        if state == "recovering" and now - start >= 90:
            warnings[n] = "stalled"
        if state == "waiting" and now - start >= 900:
            warnings[n] = "unconfirmed"
    return warnings


def alerts(db, local, cfg, doc, out, now):
    roster = cfg.get("recovery_agents", [])
    if not roster:
        return
    info = (
        None if "system/beat_source_unavailable" in out else annotate(db, cfg, doc, now)
    )
    if info is None:
        out["recovery/source"] = dict(kind="recovery_source_unavailable")
        for k, v in local.execute(
            "SELECT id,payload FROM active WHERE id GLOB 'recovery/*/*'"
        ):
            out[k] = json.loads(v)
        return
    for name, kind in info.items():
        if kind == "unseen":
            key = "recovery/" + name
            local.execute("INSERT OR IGNORE INTO monitor VALUES(?,?)", (key, now))
            started = local.execute(
                "SELECT first_seen FROM monitor WHERE agent=?", (key,)
            ).fetchone()[0]
            if 0 <= now - started < 90:
                continue
        out[f"recovery/{name}/{kind}"] = dict(agent=name, kind="recovery_" + kind)
