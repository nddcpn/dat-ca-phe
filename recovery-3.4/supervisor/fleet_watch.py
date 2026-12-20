"""Fleet-only early warnings. The regular 36h status remains a separate clock."""

import json, sqlite3
from clocks import age, rows, state

LATE_DAILY = 12 * 3600 + 900
LATE_CONFIRM = 900
PULSE_GAP = 900


def annotate(db, doc, cfg, now):
    roster = cfg.get("watch_fleet", [])
    enabled = cfg.get("pulse_agents", [])
    source = "disabled"
    seen = {}
    if enabled:
        try:
            seen = dict(
                rows(
                    db,
                    "SELECT name,seen FROM fleet_pulse WHERE name IN (NAMES)",
                    enabled,
                )
            )
            source = "ready"
        except sqlite3.OperationalError:
            source = "unavailable"
    doc["pulse_source"] = source
    for n in roster:
        s = doc["fleet"][n]
        daily = s["daily_age_s"]
        c = s["confirmation"]
        issues = []
        if daily is None:
            issues.append("daily_unknown")
        elif daily < 0:
            issues.append("daily_invalid")
        elif daily >= LATE_DAILY:
            issues.append("daily_late")
        elif daily >= LATE_CONFIRM and c in ("awaiting", "same_second"):
            issues.append("confirm_missing" if c == "awaiting" else "confirm_ambiguous")
        if n in enabled:
            gap = age(now, seen.get(n))
            level = (
                state(gap, PULSE_GAP, "recent", "missing")
                if source == "ready"
                else "unavailable"
            )
            s.update(pulse_age_s=gap, pulse=level)
            if level in ("missing", "clock_error", "unknown"):
                issues.append("pulse_" + level)
        s["issues"] = issues
    return doc


def alerts(db, local, cfg, doc, out, now):
    if not cfg.get("watch_fleet"):
        return
    if "system/beat_source_unavailable" in out:
        for k, p in local.execute(
            "SELECT id,payload FROM active WHERE id GLOB 'watch/*'"
        ):
            out[k] = json.loads(p)
        return
    annotate(db, doc, cfg, now)
    if doc["pulse_source"] == "unavailable":
        out["watch/source"] = dict(kind="pulse_source_unavailable")
        for k, p in local.execute(
            "SELECT id,payload FROM active WHERE id GLOB 'watch/*/pulse_*'"
        ):
            out[k] = json.loads(p)
    for n in cfg["watch_fleet"]:
        for issue in doc["fleet"][n]["issues"]:
            if issue == "pulse_unknown":
                key = "pulse/" + n
                local.execute("INSERT OR IGNORE INTO monitor VALUES(?,?)", (key, now))
                first = local.execute(
                    "SELECT first_seen FROM monitor WHERE agent=?", (key,)
                ).fetchone()[0]
                if 0 <= now - first < PULSE_GAP:
                    continue
            out[f"watch/{n}/{issue}"] = dict(agent=n, kind="fleet_" + issue)
