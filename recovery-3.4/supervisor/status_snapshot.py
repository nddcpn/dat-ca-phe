"""Local JSON for the existing read-only service. No listener and no app database access."""

from contextlib import closing
from pathlib import Path
from fleet_watch import annotate
import recovery_watch
import argparse, json, time
from clocks import read_snapshot
from supervisor import read_db, validate


def snapshot(path, config):
    team = validate(config)
    if "fleet" not in config:
        raise ValueError("explicit fleet roster required")
    with closing(read_db(path)) as db:
        db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        now = int(time.time())
        doc = annotate(
            db, read_snapshot(db, team, config["fleet"], now)[0], config, now
        )
        recovery_watch.annotate(db, config, doc, now)
        return doc


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("message_db")
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                snapshot(args.message_db, json.loads(args.config.read_text())), indent=2
            )
        )
    except Exception:
        raise SystemExit(
            "Snapshot unavailable. Check schema, canonical roster and read access."
        )
