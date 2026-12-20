#!/usr/bin/env python3
"""One 15s hook invocation. No task execution, no ACKs and no message content."""

import json, os, time
from pathlib import Path
import beat_common as io


def decision(data, agent, old, now, *, backoff=False):
    if data.get("agent") != agent:
        raise ValueError("wrong recipient")
    u, n = data.get("unread_urgent"), data.get("unread_normal")
    if any(type(x) is not int or x < 0 for x in (u, n)):
        raise ValueError("bad counts")
    batch = data.get("wake_batch")
    ids = data.get("pending_seqs", [])
    if not isinstance(ids, list):
        raise ValueError("bad ids")
    if batch is not None:
        if not isinstance(batch, list) or any(
            x["priority"] not in ("urgent", "normal") for x in batch
        ):
            raise ValueError("bad page")
        urgent = [x["seq"] for x in batch if x["priority"] == "urgent"]
        ids = [x["seq"] for x in batch]
        covered = len(urgent) == u and len(ids) == u + n
        signature = sorted(urgent)
    else:
        # Legacy counts identify no priorities. Any changed outstanding set may include a new urgent.
        covered = len(ids) == u + n
        signature = sorted(ids)
    if any(type(x) is not int or not 0 < x < 2**63 for x in ids) or len(ids) != len(
        set(ids)
    ):
        raise ValueError("bad ids")
    ids = sorted(ids)
    if old.get("agent") != agent:
        old = {}
    if old and not io.recent(old.get("last_pending_poll"), now, 45):
        old = {}
    repeat = old.get("urgent_ids") == signature and old.get("urgent_count") == u
    step = old.get("step", 0) if repeat and covered and backoff else 0
    if type(step) is not int or step not in range(4):
        step = 0
    retry = (45, 60, 120, 240)[step]
    wake = False
    reason = "empty"
    if u:
        # Never suppress a possibly new urgent hidden behind a page boundary.
        wake = not (covered and repeat and io.recent(old.get("urgent_at"), now, retry))
        if (
            n
            and old.get("ids") != ids
            and not io.recent(old.get("last_wake_ts"), now, 30)
        ):
            wake = True
        reason = "urgent" if wake else "urgent-retry-pending"
    elif n:
        same = covered and old.get("ids") == ids and old.get("normal_count") == n
        wake = not io.recent(old.get("last_wake_ts"), now, 60 if same else 30)
        reason = "normal-batch" if wake else "normal-wait"
    result = dict(
        wake=wake,
        reason=reason,
        unread_urgent=u,
        unread_normal=n,
        pending_seqs=ids,
        complete=covered,
    )
    saved = dict(old, agent=agent, last_pending_poll=now)
    if wake:
        saved.update(last_wake_ts=now, ids=ids, normal_count=n)
        if u:
            saved.update(
                urgent_at=now,
                urgent_ids=signature,
                urgent_count=u,
                step=min(3, step + 1) if repeat and covered and backoff else 0,
            )
    if not u:
        for k in ("urgent_at", "urgent_ids", "urgent_count", "step"):
            saved.pop(k, None)
    if not n and not u:
        saved = {"agent": agent}
    return result, saved


def poll(cfg, path):
    with io.locked(path):
        data = io.exchange(cfg, "/wake?hook=1")
        old = io.load(path)
        out, new = decision(
            data,
            cfg["agent"],
            old,
            time.time(),
            backoff=cfg.get("retry_backoff") is True,
        )
        if new != old:
            io.save(path, new)
        return out


def main():
    os.umask(0o077)
    try:
        if os.environ.get("HATCH_HOOK_DRY_RUN") == "1":
            out = dict(wake=False, reason="dry-run")
        else:
            out = poll(io.config(), Path.home() / "hooks/state/message-hub.json")
    except BlockingIOError:
        out = dict(wake=False, reason="poll-in-progress")
    except Exception:
        out = dict(wake=False, reason="poll-failed")
    print(json.dumps(out))
    return 1 if out["reason"] == "poll-failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
