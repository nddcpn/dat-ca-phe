import unittest, sqlite3, json, threading, tempfile
from pathlib import Path
import clocks, supervisor as sup, supervisor_loop as loop, delivery_fields as fields
from fixture import make, stamp, T


class Clocks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "msg.sqlite"
        self.local = self.path.with_name("notices.sqlite")
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.cfg = make(self.db)

    def read(self, t):
        return clocks.read_snapshot(
            self.db, self.cfg["agents"], self.cfg["fleet"], T + t
        )[0]

    def scan(self, t):
        self.db.commit()
        return sup.scan(self.path, None, self.local, self.cfg, now=T + t)

    def roles(self, t):
        return {
            e["destination_role"]: e
            for e in self.scan(t)
            if e.get("agent") == "sim-0"
            and "destination_role" in e
            and e["phase"] != "withdrawn"
        }

    def test_boundaries(self):
        self.assertEqual(self.read(44)["team"]["sim-0"]["hook"], "recent")
        self.assertEqual(self.read(45)["team"]["sim-0"]["hook"], "missing")
        self.assertEqual(self.read(7200)["team"]["sim-0"]["beat"], "fresh")
        self.assertEqual(self.read(7201)["team"]["sim-0"]["beat"], "stale")
        self.assertEqual(self.read(129599)["fleet_active"], 15)
        self.assertEqual(self.read(129600)["fleet_stale"], 15)

    def test_activity_and_beats_do_not_mask_each_other(self):
        self.db.execute("UPDATE hook_poll SET last_poll=?", (T + 7201,))
        self.db.execute("UPDATE agent_seen SET last_seen=?", (stamp(T + 7201),))
        row = self.read(7201)["team"]["sim-0"]
        self.assertEqual(
            (row["hook"], row["beat"], row["read_unacked"]), ("recent", "stale", 1)
        )
        self.assertEqual(len(self.roles(7201)), 2)

    def test_unknown_and_confirmation(self):
        self.db.execute("DELETE FROM fleet WHERE name='fleet-2'")
        self.db.execute("UPDATE fleet SET last_confirm_ts=last_daily_ts")
        row = self.read(2)
        self.assertEqual(row["fleet_unknown"], 1)
        self.assertEqual(row["fleet"]["fleet-1"]["confirmation"], "same_second")
        self.db.execute("UPDATE fleet SET last_confirm_ts=?", (stamp(T + 1),))
        self.assertEqual(
            self.read(2)["fleet"]["fleet-1"]["confirmation"], "observed_after_daily"
        )
        self.cfg["fleet"].append("sim-0")
        with self.assertRaises(ValueError):
            sup.validate(self.cfg)

    def test_alert_separate_receipts_and_recovery(self):
        self.assertEqual(self.roles(59), {})
        alerts = self.roles(60)
        self.assertEqual(set(alerts), {"lead", "operations"})
        sup.confirm_notice(self.local, alerts["lead"]["event_id"], "lead-proof")
        self.assertEqual(self.roles(75), {"operations": alerts["operations"]})
        self.db.execute(
            "UPDATE recipients SET state='acked',acked_at=? WHERE seq=1",
            (stamp(T + 78),),
        )
        self.assertFalse(self.roles(90))
        self.assertFalse(loop.pending_now(self.local, alerts["operations"]["event_id"]))

    def test_role_receipt_must_use_role_adapter(self):
        from types import SimpleNamespace

        site = SimpleNamespace(notify=lambda e: "generic")
        self.assertEqual(loop.route(site, {}), "generic")
        with self.assertRaises(AttributeError):
            loop.route(site, {"destination_role": "lead"})
        site.notify_role = lambda role, e: role
        self.assertEqual(loop.route(site, {"destination_role": "lead"}), "lead")

    def test_notifier_delay_isolated(self):
        alerts = self.roles(60)
        release = threading.Event()
        self.addCleanup(release.set)
        reached = threading.Event()

        def notify(e):
            if e["destination_role"] == "lead":
                release.wait(3)
            else:
                reached.set()
            return "proof"

        workers = loop.Delivery()
        workers.submit(self.local, list(alerts.values()), notify)
        self.assertTrue(reached.wait(1))
        self.assertTrue(workers.running["lead"].is_alive())
        self.scan(75)
        release.set()
        for w in workers.running.values():
            w.join(2)
        self.assertFalse(self.roles(90))

    def test_bad_clock_no_ack_suppression(self):
        self.db.execute("UPDATE hook_poll SET last_poll=?", (T + 300,))
        self.assertEqual(len(self.roles(60)), 2)
        self.assertEqual(self.read(60)["team"]["sim-0"]["hook"], "clock_error")

    def test_optional_schema_failure(self):
        self.db.execute("DROP TABLE fleet")
        self.assertEqual(len(self.roles(60)), 2)
        self.assertIn("beat_source_unavailable", {e["kind"] for e in self.scan(60)})

    def test_owner_projection(self):
        data = [dict(seq=1, ts=stamp(T))]
        self.db.execute(
            "UPDATE recipients SET state='done',updated_ts=?,acked_at=? WHERE seq=1",
            (stamp(T + 70), stamp(T + 10)),
        )
        self.db.execute(
            "INSERT INTO messages VALUES(3,'other',?,'normal',1)", (stamp(T + 18),)
        )
        self.db.execute("INSERT INTO recipients VALUES(3,'origin','read','',NULL)")
        fields.attach(self.db, data)
        self.assertEqual(data[0]["acked_at"], stamp(T + 10))
        self.assertIsNone(data[0]["replied_at"])
        self.db.execute("UPDATE messages SET sender='sim-0' WHERE seq=3")
        fields.attach(self.db, data)
        self.assertEqual(data[0]["replied_at"], stamp(T + 18))
        self.db.execute("INSERT INTO recipients VALUES(1,'other','read','',NULL)")
        fields.attach(self.db, data)
        self.assertIsNone(data[0]["acked_at"])
        self.assertIsNone(data[0]["replied_at"])
        self.assertEqual(len(data[0]["deliveries"]), 2)

    def test_legacy_timestamp_unknown(self):
        self.db.execute("ALTER TABLE recipients RENAME COLUMN acked_at TO old_ack")
        self.db.execute(
            "UPDATE recipients SET state='done',updated_ts=?", (stamp(T + 10),)
        )
        data = fields.attach(self.db, [dict(seq=1, ts=stamp(T))])
        self.assertIsNone(data[0]["acked_at"])
