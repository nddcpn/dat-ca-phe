import unittest, sqlite3, tempfile, json, threading
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime, timezone
from contextlib import closing
from unittest.mock import patch
import supervisor as s


class Supervisor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.msg = self.root / "m.db"
        self.job = self.root / "j.db"
        self.local = self.root / "local.db"
        self.cfg = json.loads(
            Path(__file__).with_name("monitor.example.json").read_text()
        )
        self.cfg["bindings"] = [
            dict(
                recipient="sample-primary",
                seq=1,
                job_id=7,
                skill="summary",
                sensitive=False,
                owner_review_allowed=True,
            )
        ]
        with closing(sqlite3.connect(self.msg)) as db, db:
            db.executescript("""CREATE TABLE hook_poll(recipient,last_poll);
            INSERT INTO hook_poll VALUES('sample-primary',0),('sample-backup',100);
            CREATE TABLE recipients(recipient,seq,state);
            INSERT INTO recipients VALUES('sample-primary',1,'read');
            CREATE TABLE messages(seq,ts,priority);
            INSERT INTO messages VALUES(1,'1970-01-01T00:00:00+00:00','normal');""")
        with closing(sqlite3.connect(self.job)) as db, db:
            db.executescript("""CREATE TABLE jobs(id,agent,state,fence,expires,result);
            INSERT INTO jobs VALUES(7,'worker-a','queued',NULL,NULL,NULL);
            CREATE TABLE agents(name,paused,keyhash);
            INSERT INTO agents VALUES('worker-a',0,1),('worker-b',0,1);
            CREATE TABLE audit(action,subject);
            CREATE TABLE c1_control(singleton,epoch,held,stop_id);
            CREATE TABLE c1_audit(epoch);
            INSERT INTO c1_control VALUES(1,3,0,NULL);
            INSERT INTO c1_audit VALUES(3);""")

    def sql(self, path, query):
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(query)

    def scan(self, t=120):
        return [
            e
            for e in s.scan(self.msg, self.job, self.local, self.cfg, t)
            if e.get("agent") == "sample-primary" and e["phase"] != "withdrawn"
        ]

    def kinds(self, t=120):
        return {e["kind"] for e in self.scan(t)}

    def test_time_and_readonly(self):
        before = [p.read_bytes() for p in (self.msg, self.job)]
        self.assertEqual(self.kinds(44), set())
        self.assertEqual(self.kinds(45), {"no_hook_contact"})
        self.assertEqual(
            self.kinds(60), {"no_hook_contact", "operator_needed", "unacknowledged"}
        )
        self.assertNotIn("owner_review_only", self.kinds(119))
        proposal = next(x for x in self.scan() if x["kind"] == "owner_review_only")
        self.assertEqual(
            (proposal["job_id"], proposal["epoch"], proposal["backup"]),
            (7, 3, "sample-backup"),
        )
        self.assertEqual(before, [p.read_bytes() for p in (self.msg, self.job)])

    def test_no_reassign_when_uncertain(self):
        for state in ("active", "stopping", "approval", "review", "done", "cancelled"):
            self.sql(self.job, "UPDATE jobs SET state='" + state + "'")
            self.assertIn("investigate_only", self.kinds())
        self.sql(
            self.job,
            "UPDATE jobs SET state='queued'; INSERT INTO audit VALUES('claim','7')",
        )
        self.assertIn("investigate_only", self.kinds())
        self.sql(self.job, "DELETE FROM audit; UPDATE c1_control SET held=1")
        self.assertIn("investigate_only", self.kinds())

    def test_closed_without_mapping_or_policy(self):
        self.cfg["bindings"][0]["sensitive"] = True
        self.assertIn("investigate_only", self.kinds())
        self.cfg["bindings"] = []
        self.assertIn("investigate_only", self.kinds())

    def test_unavailable_backup(self):
        self.cfg["agents"]["sample-backup"]["lane"] = "other"
        self.assertIn("investigate_only", self.kinds())
        self.cfg["agents"]["sample-backup"]["lane"] = "sample-lane"
        self.assertIn("investigate_only", self.kinds(160))

    def test_alert_delivery_and_recovery(self):
        event = next(e for e in self.scan() if e["kind"] == "owner_review_only")
        self.assertIn(event, self.scan(121))
        s.confirm_notice(self.local, event["event_id"], "receipt-1")
        s.confirm_notice(self.local, event["event_id"], "receipt-1")
        self.assertNotIn("owner_review_only", self.kinds(122))
        self.sql(self.msg, "UPDATE hook_poll SET last_poll=123")
        self.assertEqual(self.kinds(123), {"unacknowledged"})
        self.sql(self.msg, "UPDATE recipients SET state='acked'")
        self.assertEqual(self.kinds(124), set())
        with self.assertRaises(ValueError):
            s.confirm_notice(self.local, event["event_id"], "other")

    def test_stale_proposal_invalidated(self):
        self.assertIn("owner_review_only", self.kinds())
        self.sql(self.job, "UPDATE jobs SET state='active'")
        self.assertNotIn("owner_review_only", self.kinds())

    def test_missing_job_db_keeps_alerts(self):
        self.job.unlink()
        self.assertIn("operator_needed", self.kinds())
        self.assertFalse(self.job.exists())

    def test_wrong_state_path(self):
        with self.assertRaises(ValueError):
            s.scan(self.msg, None, self.msg, self.cfg)
