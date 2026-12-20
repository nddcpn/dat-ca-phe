"""Keep the 15-second scan independent from downstream notification latency."""

from contextlib import closing
from pathlib import Path
import json, os, sys, time, threading
from supervisor import scan, confirm_notice, read_db


def pending_now(path, event_id):
    with closing(read_db(path)) as db:
        return (
            db.execute(
                "SELECT 1 FROM notices WHERE event_id=? AND closed IS NULL AND receipt IS NULL",
                (event_id,),
            ).fetchone()
            is not None
        )


def route(site, event):
    role = event.get("destination_role")
    if role is None:
        return site.notify(event)
    if role not in ("operations", "lead"):
        raise ValueError("unknown role")
    # Never accept a generic sink receipt for a named destination.
    return site.notify_role(role, event)


def dispatch(state_db, events, notify):
    for event in events:
        try:
            if not pending_now(state_db, event["event_id"]):
                continue
            receipt = notify(event)
            if receipt:
                confirm_notice(state_db, event["event_id"], receipt)
            else:
                print("notice_unconfirmed", file=sys.stderr, flush=True)
        except Exception:
            print("notice_retry_pending", file=sys.stderr, flush=True)


class Delivery:
    """One bounded worker per destination class. Each new tick reads the durable outbox."""

    def __init__(self):
        self.running = {}

    def submit(self, path, events, notify):
        for role in ("operations", "lead", None):
            subset = [e for e in events if e.get("destination_role") == role]
            worker = self.running.get(role)
            if worker and worker.is_alive():
                print("notice_worker_still_busy", file=sys.stderr, flush=True)
                continue
            if subset:
                worker = threading.Thread(
                    target=dispatch, args=(path, subset, notify), daemon=True
                )
                self.running[role] = worker
                worker.start()


def tick(message_db, state_db, config_file, agent_db, notify, workers=None):
    cfg = json.loads(Path(config_file).read_text())
    pending = scan(message_db, agent_db, state_db, cfg)
    if workers is None:
        dispatch(state_db, pending, notify)
    else:
        workers.submit(state_db, pending, notify)


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) not in (4, 5):
        sys.exit("Usage: supervisor_loop.py MESSAGE_DB STATE_DB CONFIG [AGENT_DB]")
    import site_notifier

    def notify(event):
        return route(site_notifier, event)

    workers = Delivery()
    while True:
        start = time.monotonic()
        try:
            tick(
                *sys.argv[1:4],
                sys.argv[4] if len(sys.argv) == 5 else None,
                notify,
                workers
            )
        except Exception:
            print("supervisor_scan_failed", file=sys.stderr, flush=True)
        time.sleep(max(1, 15 - (time.monotonic() - start)))
