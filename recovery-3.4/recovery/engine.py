"""One bounded hook invocation per canonical team/fleet identity. No job execution."""

import json, os, time, uuid, sys
from pathlib import Path
import beat_common as io
import beat_runner
import poll_wake
import checkpoint


def kernel_id():
    return str(uuid.UUID(Path("/proc/sys/kernel/random/boot_id").read_text().strip()))


def report(cfg, session, phase, revision=0, review=False):
    data = dict(
        name=cfg["agent"],
        role=session["role"],
        op=session["op"],
        phase=phase,
        revision=revision,
        review=review,
    )
    r = io.exchange(cfg, "/recovery/status", data)
    if (
        not isinstance(r, dict)
        or any(r.get(k) != data[k] for k in ("name", "role", "op"))
        or r.get("state") not in ("recovering", "blocked", "waiting", "ready", "review")
        or type(r.get("started")) is not int
        or type(r.get("revision")) is not int
    ):
        raise ValueError("unconfirmed recovery")
    if phase in ("check", "confirm") and (
        r["state"] not in ("waiting", "review", "ready")
        or r["revision"] != revision
        or (review and r["state"] != "review")
    ):
        raise ValueError("reconciliation required")
    return r


def response(reason, wake=False):
    return dict(reason=reason, wake=wake)


def restore(data, cfg, session):
    try:
        doc = checkpoint.restore(data, cfg["agent"], session["chat"])
        if doc["revision"] < session.get("floor", -1):
            raise ValueError("old revision")
        return doc
    except Exception:
        (data / "context.json").unlink(missing_ok=True)
        session["state"] = "blocked"
        io.save(data / "session.json", session)
        report(cfg, session, "blocked")
        raise


def tick(data, cfg, scope, boot, now, *, action="tick", repaired=False):
    """Caller holds the workspace lock. Only explicit recipient self-checks use confirm."""
    if cfg["agent"] != scope["name"]:
        raise ValueError("wrong agent")
    role = scope["role"]
    if role not in ("team", "fleet"):
        raise ValueError("wrong role")
    beatpath = data / (role + "-heartbeat.json")
    sesspath = data / "session.json"
    s = io.load(sesspath)
    if s and any(s.get(k) != v for k, v in scope.items()):
        raise ValueError("wrong scope")
    changed = s.get("boot") != boot
    if action == "confirm":
        if (
            role != "fleet"
            or changed
            or s.get("state") not in ("waiting", "review", "ready")
        ):
            raise ValueError("no matching attempt")
        doc = restore(data, cfg, s)
        result = beat_runner.submit(role, cfg, beatpath, now, confirm=True)
        if not result["beat"] and result["reason"] != "already-confirmed":
            raise ValueError("unconfirmed")
        prev = s["state"]
        if prev in ("waiting", "review"):
            r = report(
                cfg,
                s,
                "confirm",
                doc["revision"],
                bool(doc["open_jobs"] or doc["open_seqs"]),
            )
            s.update(state=r["state"], floor=doc["revision"])
            io.save(sesspath, s)
        return response("confirmation-recorded")

    # First install, new kernel, repaired code or a long scheduler gap. Never use
    # the local boot identifier as a network credential or as proof of life.
    restart = (
        changed
        or s.get("recheck") is True
        or repaired
        or (
            s.get("state") in ("waiting", "review", "ready")
            and not io.recent(s.get("tick"), now, 90)
        )
    )
    if restart:
        s = dict(
            scope,
            boot=boot,
            op=uuid.uuid4().hex,
            state="starting",
            floor=s.get("floor", -1),
            tick=now,
        )
        io.save(sesspath, s)
    cold = s["state"] in ("starting", "blocked")
    if cold:
        receipt = report(cfg, s, "begin")
        s["floor"] = max(receipt["revision"], s["floor"])
    elif s["state"] not in ("review", "waiting", "ready"):
        raise ValueError("unknown session")
    doc = restore(data, cfg, s)
    review = bool(doc["open_seqs"] or doc["open_jobs"])
    # Maintain the ordinary 15s team poll even when the resource check fails.
    notice = response("idle")
    if role == "team":
        incoming = io.exchange(cfg, "/wake?hook=1")
        previous = {} if cold else io.load(data / "wake.json")
        notice, proposed = poll_wake.decision(
            incoming,
            cfg["agent"],
            previous,
            now,
            backoff=cfg.get("retry_backoff") is True,
        )
    daily = False
    if cold or not io.recent(s.get("check"), now, 300):
        try:
            if (
                not cold
                and role == "team"
                and io.recent(io.load(beatpath).get("daily"), now, 3600)
            ):
                result = dict(beat=False)
            else:
                result = beat_runner.submit(
                    role,
                    cfg,
                    beatpath,
                    now,
                    force=cold,
                    scheduled=(not cold and role == "fleet"),
                    recovery_id=s["op"] if cold else None,
                )
            daily = role == "fleet" and (
                result["beat"] or (cold and result.get("reason") == "already-recovered")
            )
            s["check"] = now
        except Exception:
            if cold:
                raise
            s["check"] = now
            print("heartbeat_unconfirmed", file=sys.stderr)
    if cold:
        r = report(cfg, s, "check", doc["revision"], review)
        s.update(state=r["state"], floor=doc["revision"])
        if s["state"] == "review":
            notice = response("review-required", True)
    if role == "team":
        if s["state"] == "review" and notice["wake"]:
            notice = response("review-required", True)
        if proposed != previous:
            io.save(data / "wake.json", proposed)
    if daily and s["state"] != "review":
        notice = response("fleet-self-check", True)
    s["tick"] = now
    io.save(sesspath, s)
    # A hint is never an ACK and never a work authorization.
    return dict(wake=notice["wake"], reason=notice["reason"], state=s["state"])


def cli(data, scope, action, repaired):
    cfg = io.config()
    if cfg["agent"] != scope["name"]:
        raise ValueError("wrong identity")
    if action == "recheck":
        path = data / "session.json"
        session = io.load(path)
        if not session or any(session.get(k) != v for k, v in scope.items()):
            raise ValueError("no session")
        session["recheck"] = True
        io.save(path, session)
        print("Recheck requested for next tick")
        return
    if action == "save":
        raw = sys.stdin.buffer.read(checkpoint.LIMIT + 1025)
        if len(raw) > checkpoint.LIMIT + 1024:
            raise ValueError("too large")
        update = json.loads(raw)
        previous = io.load(data / "session.json")
        if update.get("expected_revision", -1) < previous.get("floor", -1):
            raise ValueError("stale checkpoint")
        revision = checkpoint.save(data, scope["name"], scope["chat"], update)
        if previous:
            previous.update(floor=revision)
            io.save(data / "session.json", previous)
        checkpoint.restore(data, scope["name"], scope["chat"])
        print(json.dumps(dict(saved_revision=revision)))
        return
    result = tick(
        data,
        cfg,
        scope,
        kernel_id(),
        int(time.time()),
        action=action,
        repaired=repaired,
    )
    if action == "tick":
        print(("wake " if result["wake"] else "silent ") + result["reason"])
    else:
        print(json.dumps(result))


def main():
    os.umask(0o077)
    try:
        _, agent, role, chat, action, repair = sys.argv
        if action not in ("tick", "recheck", "save", "confirm"):
            raise ValueError("invalid action")
        root = Path(__file__).resolve().parent.parent
        cli(
            root / "data", dict(name=agent, role=role, chat=chat), action, repair == "1"
        )
    except Exception:
        print("recovery_unconfirmed", file=sys.stderr)
        return 1
    return 0
