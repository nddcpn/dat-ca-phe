import sqlite3, tempfile, threading, unittest, os, subprocess, json
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
from fixture import make, T, stamp
from clocks import read_snapshot
import beat_runner, beat_common, fleet_watch, fleet_pulse, supervisor

ROOT = Path(__file__).resolve().parents[1]
AGENT = "fleet-0"


class Fleet(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.dbpath = self.home / "messages.db"
        self.db = sqlite3.connect(self.dbpath)
        self.addCleanup(self.db.close)
        self.cfg = make(self.db)
        self.cfg.update(watch_fleet=[AGENT], pulse_agents=[AGENT])
        self.hub = SimpleNamespace(
            db=self.db,
            lock=threading.Lock(),
            fleet_names={AGENT},
            fleet_by_ip={"peer": {"name": AGENT}},
        )
        self.local = self.home / "notices.db"

    def install(self):
        fleet_pulse.install(self.hub, [AGENT])

    def pulse(self, t):
        with patch.object(fleet_pulse.time, "time", return_value=T + t):
            return fleet_pulse.receive(self.hub, AGENT, "peer", {"name": AGENT}, ())[0]

    def snapshot(self, t):
        doc = read_snapshot(self.db, self.cfg["agents"], self.cfg["fleet"], T + t)[0]
        return fleet_watch.annotate(self.db, doc, self.cfg, T + t)["fleet"][AGENT]

    def events(self, t):
        self.db.commit()
        data = supervisor.scan(self.dbpath, None, self.local, self.cfg, T + t)
        return {
            x["kind"]: x
            for x in data
            if x["phase"] != "withdrawn" and x.get("agent", AGENT) == AGENT
        }

    def test_pulse_does_not_refresh_health_or_confirmation(self):
        self.install()
        self.assertEqual(self.pulse(129601), 200)
        s = self.snapshot(129601)
        self.assertEqual(
            (s["pulse"], s["beat"], s["confirmation"]), ("recent", "stale", "awaiting")
        )
        self.assertIn("fleet_daily_late", self.events(129601))
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM hook_poll WHERE recipient=?", (AGENT,)
            ).fetchone()[0],
            0,
        )

    def test_disabled_and_wrong_identity(self):
        self.assertEqual(self.pulse(0), 404)
        self.install()
        for src, name, payload, team in [
            ("other", AGENT, {"name": AGENT}, ()),
            ("peer", "unauthorized", {"name": AGENT}, ()),
            ("peer", AGENT, {"name": "other"}, ()),
            ("peer", AGENT, {"name": AGENT}, (AGENT,)),
            ("peer", AGENT, {"name": AGENT, "ts": 99}, ()),
        ]:
            self.assertNotEqual(
                fleet_pulse.receive(self.hub, name, src, payload, team)[0], 200
            )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM fleet_pulse").fetchone()[0], 0
        )

    def test_route_contract(self):
        self.install()
        h = SimpleNamespace(
            headers={"Content-Length": "18"},
            client_address=("peer", 0),
            _read_json=lambda: {"name": AGENT},
            _reply=lambda *args: args,
        )
        self.assertEqual(
            fleet_pulse.route(h, self.hub, AGENT, ()),
            (200, "pulse-v1 " + AGENT, "text/plain"),
        )
        h.headers = {"Content-Length": "999"}
        self.assertEqual(fleet_pulse.route(h, self.hub, AGENT, ())[0], 400)
        self.assertTrue(h.close_connection)

    def test_three_missed_pulses_restart_and_recovery(self):
        self.install()
        self.pulse(0)
        self.assertNotIn("fleet_pulse_missing", self.events(899))
        first = self.events(900)["fleet_pulse_missing"]
        self.assertEqual(
            self.events(915)["fleet_pulse_missing"]["event_id"], first["event_id"]
        )
        self.pulse(920)
        notices = self.events(930)
        self.assertNotIn("fleet_pulse_missing", notices)
        self.assertIn("fleet_confirm_missing", notices)

    def test_never_started_grace(self):
        self.install()
        self.assertNotIn("fleet_pulse_unknown", self.events(0))
        self.assertNotIn("fleet_pulse_unknown", self.events(899))
        self.assertIn("fleet_pulse_unknown", self.events(900))

    def test_late_script_vs_real_confirmation(self):
        self.install()
        self.assertNotIn("fleet_confirm_missing", self.events(899))
        self.assertIn("fleet_confirm_missing", self.events(900))
        self.db.execute(
            "UPDATE fleet SET last_confirm_ts=last_daily_ts WHERE name=?", (AGENT,)
        )
        self.assertIn("fleet_confirm_ambiguous", self.events(915))
        self.db.execute(
            "UPDATE fleet SET last_confirm_ts=?,last_seen=? WHERE name=?",
            (stamp(T + 930), stamp(T + 930), AGENT),
        )
        self.assertNotIn("fleet_confirm_missing", self.events(935))
        self.assertNotIn("fleet_daily_late", self.events(44099))
        self.assertIn("fleet_daily_late", self.events(44100))

    def test_missing_schema_is_not_an_outage(self):
        notices = self.events(1200)
        self.assertIn("pulse_source_unavailable", notices)
        self.assertNotIn("fleet_pulse_missing", notices)
        self.assertIn("fleet_confirm_missing", notices)
        self.cfg["pulse_agents"] = []
        self.assertNotIn("pulse_source_unavailable", self.events(1215))

    def test_roster_separation(self):
        self.cfg["pulse_agents"] = ["sim-0"]
        with self.assertRaises(ValueError):
            supervisor.validate(self.cfg)

    def test_delivery_failure_retry_without_forging_confirmation(self):
        path = self.home / "beat.json"
        ok = dict(name=AGENT, ok=True, kind="daily", ts=stamp(T))

        def send(t):
            return beat_runner.submit(
                "fleet", dict(agent=AGENT), path, T + t, scheduled=True
            )["beat"]

        with patch.object(
            beat_runner, "collect", return_value=({}, {}, "ok")
        ), patch.object(
            beat_common, "exchange", side_effect=[ok, TimeoutError(), ok]
        ) as transport:
            self.assertTrue(send(0))
            self.assertFalse(send(42900))
            with self.assertRaises(TimeoutError):
                send(43200)
            self.assertTrue(send(43500))
            self.assertFalse(send(43800))
            self.assertTrue(
                all(c.args[2]["kind"] == "daily" for c in transport.call_args_list)
            )
            self.assertFalse("confirmed_daily" in beat_common.load(path))

    def test_daily_wrapper_only_wakes_on_qualified_success(self):
        import sys

        cfg = self.home / "hooks/config"
        cfg.mkdir(parents=True)
        scripts = self.home / "hooks/scripts"
        scripts.mkdir()
        (cfg / "fleet-python").write_text(sys.executable + "\n")
        runtime = self.home / "runtime"
        runtime.write_text("silent() { echo SILENT; }\nwake() { echo WAKE; }\n")
        for code, expected in [
            ("""print('{"beat":true,"reply":{"kind":"daily","ok":true}}')""", "WAKE"),
            ("""print('{"beat":false,"reason":"throttled"}')""", "SILENT"),
            (
                """print('{"beat":true,"reply":{"kind":"confirm","ok":true}}')""",
                "SILENT",
            ),
            ("raise SystemExit(1)", "SILENT"),
        ]:
            (scripts / "fleet-heartbeat.py").write_text(code)
            result = subprocess.run(
                ["/bin/bash", str(ROOT / "fleet/fleet-daily-hook.sh")],
                env={
                    "HOME": str(self.home),
                    "PATH": os.defpath,
                    "HATCH_HOOK_RUNTIME": str(runtime),
                },
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.stdout.strip(), expected)

    def test_bash_pulse_without_python(self):
        cfg = self.home / "hooks/config"
        cfg.mkdir(parents=True)
        client = self.home / "curl-sim"
        client.write_text(
            '#!/bin/bash\n[[ "$http_proxy" == *:3130 ]] || exit 1\nprintf "%s" "$RESULT"\n'
        )
        client.chmod(0o700)
        origin = "http" + "://" + ".".join(map(str, [100, 64, 0, 1])) + ":7777"
        path = cfg / "fleet-pulse"
        path.write_text(AGENT + "\n" + origin + "\n" + str(client) + "\n")

        def call(result):
            return subprocess.run(
                ["/bin/bash", str(ROOT / "fleet" / "fleet-pulse.sh")],
                env={
                    "HOME": str(self.home),
                    "PATH": "/does-not-exist",
                    "HTTPS_PROXY": "http" + "://proxy.invalid:5000",
                    "RESULT": result,
                },
                capture_output=True,
                text=True,
            )

        self.assertEqual(call("pulse-v1 fleet-0|200").returncode, 0)
        self.assertNotEqual(call("pulse-v1 fleet-1|200").returncode, 0)
        self.assertNotEqual(call("pulse-v1 fleet-0|302").returncode, 0)
        path.write_text(
            AGENT + "\n" + "http" + "://outside.invalid:3333\n" + str(client) + "\n"
        )
        self.assertNotEqual(call("pulse-v1 fleet-0|200").returncode, 0)
