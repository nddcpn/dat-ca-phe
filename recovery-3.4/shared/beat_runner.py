"""Common hourly team and 12-hour fleet script. No model work."""

import argparse, json, os, shutil, subprocess, time
from datetime import datetime
from pathlib import Path
import beat_common as io


def collect():
    health, services = {}, {}
    try:
        du = shutil.disk_usage(os.path.expanduser("~"))
        health["disk_pct"] = round(du.used * 100 / du.total)
    except Exception:
        pass
    try:
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            mem[k] = int(v.split()[0])
        health["mem_pct"] = round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"]))
    except Exception:
        pass
    try:
        health["load1"] = round(os.getloadavg()[0], 2)
        health["uptime_h"] = round(
            float(Path("/proc/uptime").read_text().split()[0]) / 3600
        )
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["/opt/hatch/bin/tailscale", "status"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        services["tailscale"] = (
            "connected" if out.stdout.startswith("Connected") else "down"
        )
    except Exception:
        services["tailscale"] = "unknown"
    services["workspace"] = (
        "ok" if os.path.exists(os.path.expanduser("~/MEMORY.md")) else "missing"
    )
    status = (
        "ok"
        if services.get("tailscale") == "connected" and health.get("disk_pct", 100) < 90
        else "degraded"
    )
    return health, services, status


def submit(
    role,
    cfg,
    path,
    now,
    *,
    confirm=False,
    force=False,
    scheduled=False,
    status=None,
    token_usage=None,
    recovery_id=None
):
    if role not in ("team", "fleet") or (role == "team" and confirm):
        raise ValueError("invalid role")
    if scheduled and (role != "fleet" or confirm or force):
        raise ValueError("scheduled check must be a regular fleet beat")
    kind = "confirm" if confirm else "daily"
    with io.locked(path):
        old = io.load(path)
        if old.get("agent", cfg["agent"]) != cfg["agent"]:
            old = {}
        last = old.get("daily", old.get("last"))
        if (
            recovery_id is not None
            and old.get("recovery_id") == recovery_id
            and not confirm
        ):
            return dict(beat=False, reason="already-recovered")
        if not force:
            if not confirm and io.recent(
                last, now, 3300 if role == "team" else (43200 if scheduled else 39600)
            ):
                return dict(beat=False, reason="throttled")
            if confirm and last is None:
                return dict(beat=False, reason="no-local-daily")
            if confirm and old.get("confirmed_daily") == last:
                return dict(beat=False, reason="already-confirmed")
        health, services, condition = collect()
        body = dict(
            kind=kind,
            version="beats-3.4",
            status=status or condition,
            health=health,
            services=services,
        )
        if token_usage is not None:
            body["token_usage"] = token_usage[:64]
        reply = io.exchange(cfg, "/heartbeat", body)
        if (
            reply.get("ok") is not True
            or reply.get("name") != cfg["agent"]
            or reply.get("kind", kind) != kind
            or (role == "fleet" and reply.get("kind") != kind)
            or datetime.fromisoformat(reply["ts"]).tzinfo is None
        ):
            raise ValueError("unconfirmed beat")
        updated = dict(old, agent=cfg["agent"])
        if confirm:
            updated.update(confirmed_daily=last, confirm=now)
        else:
            updated.update(daily=now, last=now)
            if recovery_id is not None:
                updated["recovery_id"] = recovery_id
            updated.pop("confirmed_daily", None)
        io.save(path, updated)
        return dict(
            beat=True,
            reply={
                k: reply[k]
                for k in ("ok", "name", "kind", "ts", "next_beat_s")
                if k in reply
            },
        )


def main(role):
    os.umask(0o077)
    ap = argparse.ArgumentParser()
    ap.add_argument("--scheduled", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--confirm", action="store_true")
    ap.add_argument("--token-usage")
    ap.add_argument("--status")
    opts = ap.parse_args()
    path = Path.home() / ("hooks/state/" + role + "-heartbeat.json")
    try:
        if os.environ.get("HATCH_HOOK_DRY_RUN") == "1":
            result = dict(beat=False, reason="dry-run")
        else:
            result = submit(role, io.config(), path, time.time(), **vars(opts))
    except BlockingIOError:
        result = dict(beat=False, reason="in-progress")
    except Exception:
        print(json.dumps(dict(beat=False, reason="heartbeat-unconfirmed")))
        return 1
    print(json.dumps(result))
    return int(result.get("reason") == "no-local-daily")
