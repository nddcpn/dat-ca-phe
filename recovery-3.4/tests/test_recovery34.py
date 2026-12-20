"""Disposable Hub and hook chain. Faults only affect private temporary directories."""

import hashlib, json, os, shutil, sqlite3, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import beat_common as io
import beat_runner, checkpoint, engine, prepare, recovery_status as hubmod, supervisor, status_snapshot
from fixture import T, stamp, make


class System:
    def __init__(self, root, role):
        self.root = root
        self.role = role
        self.team = ["sim-0", "sim-1"]
        self.name = "sim-0" if role == "team" else "fleet-0"
        self.scope = dict(role=role, name=self.name, chat="thread")
        self.cfg = dict(agent=self.name)
        self.path = root / "db"
        self.db = sqlite3.connect(self.path)
        self.roster = make(self.db)
        self.roster["recovery_agents"] = [self.name]
        self.db.execute("DELETE FROM recipients")
        self.db.execute("DELETE FROM hook_poll")
        self.db.execute("UPDATE agent_seen SET last_beat_ts=NULL")
        self.db.execute("UPDATE fleet SET last_daily_ts=NULL,last_seen=NULL")
        self.db.commit()
        self.hub = SimpleNamespace(
            db=self.db,
            lock=threading.Lock(),
            fleet_names={"fleet-0"},
            fleet_by_ip={"fleet-peer": {"name": "fleet-0"}},
            allowlist={"team-peer": "sim-0"},
        )
        hubmod.install(self.hub, {self.name: role}, self.team)
        self.data = root / "data"
        checkpoint.initialize(self.data, self.name, "thread")
        self.calls = []
        self.now = T
        self.boot = "kernel-a"
        self.drop = None
        self.failure = None

    def save(self, expected=0, seqs=None, jobs=None):
        return checkpoint.save(
            self.data,
            self.name,
            "thread",
            dict(
                agent=self.name,
                chat="thread",
                expected_revision=expected,
                summary="PRIVATE-SYNTHETIC",
                open_seqs=seqs or [],
                open_jobs=jobs or [],
            ),
        )

    def packet(self, req):
        with patch.object(hubmod.time, "time", return_value=self.now):
            return hubmod.handle(
                self.hub, self.name, self.role + "-peer", req, self.team
            )

    def exchange(self, cfg, path, body=None):
        self.calls.append((path, body))
        if self.failure == path:
            raise TimeoutError()
        if path == "/recovery/status":
            code, out = self.packet(body)
            if code != 200:
                raise RuntimeError("rejected")
            if self.drop == body["phase"]:
                self.drop = None
                raise TimeoutError()
            return out
        if path == "/wake?hook=1":
            if self.role != "team":
                raise AssertionError("fleet inbox forbidden")
            with self.db:
                self.db.execute(
                    "INSERT OR REPLACE INTO hook_poll VALUES(?,?)",
                    (self.name, self.now),
                )
            ids = [
                r[0]
                for r in self.db.execute(
                    "SELECT seq FROM recipients WHERE recipient=? AND state IN ('read','unread')",
                    (self.name,),
                )
            ]
            return dict(
                agent=self.name,
                unread_urgent=len(ids),
                unread_normal=0,
                pending_seqs=ids,
            )
        if path == "/heartbeat":
            kind = body["kind"]
            with self.db:
                if self.role == "team":
                    self.db.execute(
                        "UPDATE agent_seen SET last_beat_ts=? WHERE name=?",
                        (stamp(self.now), self.name),
                    )
                else:
                    col = "last_daily_ts" if kind == "daily" else "last_confirm_ts"
                    self.db.execute(
                        "UPDATE fleet SET last_seen=?," + col + "=? WHERE name=?",
                        (stamp(self.now), stamp(self.now), self.name),
                    )
            return dict(ok=True, name=self.name, kind=kind, ts=stamp(self.now))
        raise AssertionError("unexpected route")

    def tick(self, t=0, **kwargs):
        self.now = T + t
        with patch.object(io, "exchange", side_effect=self.exchange), patch.object(
            beat_runner, "collect", return_value=({}, {}, "ok")
        ):
            return engine.tick(
                self.data, self.cfg, self.scope, self.boot, self.now, **kwargs
            )

    def log(self):
        return [
            r[0]
            for r in self.db.execute("SELECT state FROM recovery_history ORDER BY id")
        ]

    def events(self, t):
        return {
            x["kind"]
            for x in supervisor.scan(
                self.path, None, self.root / "notices", self.roster, T + t
            )
            if x["phase"] != "withdrawn"
            and x.get("agent") == self.name
            and x["kind"].startswith("recovery_")
        }

    def add(self, state):
        self.db.execute(
            "INSERT INTO recipients VALUES(1,?,?,?,NULL)", (self.name, state, stamp(T))
        )
        self.db.commit()


class Recovery(unittest.TestCase):
    def system(self, role="team"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        s = System(Path(tmp.name), role)
        self.addCleanup(s.db.close)
        return s

    def test_team_kernel_change_forces_heartbeat_and_rearms_read(self):
        s = self.system()
        s.add("read")
        s.save()
        first = s.tick()
        self.assertEqual((first["reason"], first["state"]), ("urgent", "ready"))
        self.assertFalse(s.tick(15)["wake"])
        s.boot = "kernel-b"
        (s.data / "context.json").unlink()
        self.assertTrue(s.tick(30)["wake"])
        self.assertEqual(s.log(), ["recovering", "ready"] * 2)
        self.assertEqual([x for x, _ in s.calls].count("/heartbeat"), 2)
        self.assertEqual(
            json.loads((s.data / "context.json").read_text())["summary"],
            "PRIVATE-SYNTHETIC",
        )
        self.assertNotIn("PRIVATE-SYNTHETIC", str(s.calls))
        self.assertNotIn("kernel-", str(s.calls))
        self.assertEqual(
            s.db.execute("SELECT state FROM recipients").fetchone()[0], "read"
        )

    def test_team_idle_remains_silent_even_after_scheduler_gap(self):
        s = self.system()
        for t in (0, 15, 30, 120, 135):
            self.assertFalse(s.tick(t)["wake"])
        self.assertEqual(s.log(), ["recovering", "ready"] * 2)

    def test_fleet_return_and_recipient_confirmation(self):
        s = self.system("fleet")
        self.assertEqual(
            s.tick(), dict(state="waiting", wake=True, reason="fleet-self-check")
        )
        self.assertFalse(s.tick(15)["wake"])
        self.assertEqual(s.events(900), {"recovery_unconfirmed"})
        self.assertNotIn("/wake?hook=1", str(s.calls))
        self.assertNotIn("confirm", [b.get("kind") for _, b in s.calls])
        s.tick(920, action="confirm")
        self.assertEqual(s.log(), ["recovering", "waiting", "ready"])
        self.assertFalse(s.events(930))
        s.boot = "kernel-b"
        with self.assertRaises(ValueError):
            s.tick(931, action="confirm")
        self.assertEqual(s.tick(935)["state"], "waiting")

    def test_fleet_scheduled_check_is_ordinary_not_recovery(self):
        s = self.system("fleet")
        s.tick()
        s.tick(2, action="confirm")
        local = io.load(s.data / "session.json")
        local["tick"] = T + 43200 - 15
        io.save(s.data / "session.json", local)
        self.assertEqual(s.tick(43200)["reason"], "fleet-self-check")
        self.assertFalse(s.tick(43215)["wake"])
        self.assertEqual(s.log(), ["recovering", "waiting", "ready"])

    def test_checkpoint_revision_conflict_and_owner(self):
        s = self.system()
        self.assertEqual(s.save(), 1)
        with self.assertRaises(ValueError):
            s.save(0)
        with self.assertRaises(ValueError):
            checkpoint.restore(s.data, s.name, "wrong")
        self.assertEqual(s.save(1), 2)

    def test_blocked_on_corrupt_digest(self):
        s = self.system()
        s.save()
        s.tick()
        with sqlite3.connect(s.data / "checkpoint.db") as db:
            db.execute("UPDATE checkpoint SET digest='broken'")
        db.close()
        s.boot = "replacement"
        with self.assertRaises(ValueError):
            s.tick(15)
        self.assertEqual(s.log()[-1], "blocked")
        self.assertFalse((s.data / "context.json").exists())
        self.assertEqual(s.events(16), {"recovery_blocked"})

    def test_missing_checkpoint_never_reseeded(self):
        s = self.system()
        (s.data / "checkpoint.db").unlink()
        with self.assertRaises(ValueError):
            s.tick()
        self.assertFalse((s.data / "checkpoint.db").exists())
        self.assertEqual(s.log(), ["recovering", "blocked"])

    def test_older_valid_db_rejected_even_after_state_wipe(self):
        s = self.system()
        path = s.data / "checkpoint.db"
        old = path.read_bytes()
        s.save()
        s.tick()
        path.write_bytes(old)
        (s.data / "session.json").unlink()
        with self.assertRaises(ValueError):
            s.tick(15)
        self.assertEqual(s.log()[-1], "blocked")

    def test_interrupted_job_is_review_only(self):
        s = self.system()
        s.save(jobs=[99])
        self.assertEqual(s.tick()["reason"], "review-required")
        self.assertEqual(s.events(1), {"recovery_review"})
        self.assertNotIn("99", str([b.get("open_jobs") for _, b in s.calls if b]))
        self.assertFalse(any("/jobs" in p or "/claim" in p for p, _ in s.calls))

    def test_unfinished_recipient_ack_caught_without_local_ref(self):
        s = self.system()
        s.add("acked")
        self.assertEqual(s.tick()["state"], "review")
        self.assertFalse(s.tick(15)["wake"])
        self.assertNotIn("/ack", str(s.calls))

    def test_lost_status_receipt_is_idempotent(self):
        s = self.system()
        s.drop = "check"
        with self.assertRaises(TimeoutError):
            s.tick()
        self.assertEqual(s.tick(15)["state"], "ready")
        self.assertEqual(s.log(), ["recovering", "ready"])
        self.assertEqual([p for p, _ in s.calls].count("/heartbeat"), 1)

    def test_missing_poll_never_reports_ready(self):
        s = self.system()
        s.failure = "/wake?hook=1"
        with self.assertRaises(TimeoutError):
            s.tick()
        self.assertEqual(s.events(90), {"recovery_stalled"})
        s.failure = None
        s.tick(91)
        self.assertEqual(s.log(), ["recovering", "ready"])

    def test_new_attempt_rejects_late_device(self):
        s = self.system()
        s.tick()
        old = s.calls[-1][1]
        s.boot = "kernel-b"
        s.tick(15)
        self.assertEqual(s.packet(old)[0], 409)
        self.assertEqual(s.packet(dict(old, phase="begin"))[0], 409)

    def test_server_validates_auth_and_prerequisites(self):
        s = self.system()
        req = dict(
            op="e" * 32,
            name=s.name,
            role=s.role,
            phase="begin",
            revision=0,
            review=False,
        )
        self.assertEqual(
            hubmod.handle(s.hub, s.name, "other-peer", req, s.team)[0], 403
        )
        self.assertEqual(s.packet(dict(req, name="sim-1"))[0], 403)
        self.assertEqual(s.packet(dict(req, revision=True))[0], 400)
        self.assertEqual(s.packet(req)[0], 200)
        self.assertEqual(s.packet(dict(req, phase="check"))[0], 409)
        self.assertEqual(s.log(), ["recovering"])

    def test_status_history_not_a_liveness_override(self):
        s = self.system()
        s.tick()
        with patch("time.time", return_value=T + 100):
            status = status_snapshot.snapshot(s.path, s.roster)["team"][s.name]
        self.assertEqual(status["last_recovery"]["state"], "ready")
        self.assertEqual(status["hook"], "missing")

    def test_audit_append_only_and_status_atomic(self):
        s = self.system()
        s.tick()
        for sql in (
            "DELETE FROM recovery_history",
            "UPDATE recovery_history SET state='bad'",
        ):
            with self.assertRaises(sqlite3.IntegrityError), s.db:
                s.db.execute(sql)
        s.db.execute(
            "CREATE TRIGGER reject_write BEFORE INSERT ON recovery_history BEGIN SELECT RAISE(ABORT,'test'); END"
        )
        s.boot = "replacement"
        with self.assertRaises(sqlite3.IntegrityError):
            s.tick(30)
        self.assertEqual(
            s.db.execute("SELECT COUNT(*) FROM agent_recovery").fetchone()[0], 1
        )
        self.assertEqual(s.log(), ["recovering", "ready"])

    def test_review_survives_next_mail_and_cannot_replay(self):
        s = self.system()
        s.save(seqs=[77])
        s.tick()
        s.add("read")
        self.assertEqual(s.tick(15)["reason"], "review-required")
        self.assertEqual(
            s.db.execute("SELECT state FROM recipients").fetchone()[0], "read"
        )

    def test_fleet_cannot_autoconfirm_or_match_an_old_beat(self):
        s = self.system("fleet")
        s.tick()
        request = s.calls[-1][1]
        self.assertEqual(s.packet(dict(request, phase="confirm"))[0], 409)
        s.db.execute("UPDATE fleet SET last_confirm_ts=last_daily_ts")
        s.db.commit()
        self.assertEqual(s.packet(dict(request, phase="confirm"))[0], 409)
        self.assertEqual(s.log()[-1], "waiting")

    def test_missing_recovery_schema_does_not_mask_missing_hook(self):
        s = self.system()
        s.db.execute("DROP TABLE agent_recovery")
        self.assertIn(
            "recovery_source_unavailable",
            {
                e["kind"]
                for e in supervisor.scan(s.path, None, s.root / "notices", s.roster, T)
            },
        )
        self.assertIn(
            "no_hook_contact",
            {
                e["kind"]
                for e in supervisor.scan(
                    s.path, None, s.root / "notices", s.roster, T + 46
                )
            },
        )

    def test_route_disabled_and_oversize(self):
        s = self.system()
        del s.hub.recovery_roles
        self.assertEqual(s.packet({})[0], 404)
        h = SimpleNamespace(
            headers={"Content-Length": "1500"}, _reply=lambda code, obj: code
        )
        self.assertEqual(hubmod.route(h, s.hub, s.name, s.team), 400)
        self.assertTrue(h.close_connection)


class Bootstrap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = self.home / "hooks/config"
        self.cfg.mkdir(parents=True)
        origin = "http" + "://" + ".".join(map(str, [100, 64, 0, 2])) + ":7777"
        io.save(self.cfg / "agenthub.json", dict(agent="sim-0", origin=origin))
        self.runtime = self.home / "runtime"
        self.runtime.write_text("wake() { echo WAKE; }\nsilent() { echo SILENT; }\n")
        self.env = dict(
            HOME=str(self.home), PATH=os.defpath, HATCH_HOOK_RUNTIME=str(self.runtime)
        )
        self.sample = json.dumps(
            dict(
                agent="sim-0",
                chat="thread",
                expected_revision=0,
                summary="local-only",
                open_seqs=[1],
                open_jobs=[],
            )
        )

    def launch(self, mode="save", extra=None):
        return subprocess.run(
            ["/bin/bash", self.root / "run.sh", mode],
            input=self.sample,
            capture_output=True,
            text=True,
            env=dict(self.env, **(extra or {})),
            timeout=15,
        )

    def stage(self, reserve=False):
        primary = Path(sys.executable).resolve()
        alt = None
        if reserve:
            system = Path("/usr/bin/python3").resolve()
            if (
                not system.exists()
                or subprocess.run(
                    [
                        system,
                        "-ISB",
                        "-c",
                        "import sys;sys.exit(sys.version_info<(3,11))",
                    ]
                ).returncode
            ):
                self.skipTest("relocation drill needs system Python >= 3.11")
            alt = system
            primary = self.home / "replaceable"
            shutil.copy(system, primary)
        self.primary = primary
        self.root = prepare.provision(
            self.home,
            "sim-0",
            "team",
            "thread",
            primary,
            prepare.digest(primary),
            alt,
            prepare.digest(alt) if alt else None,
        )

    def test_missing_runtime_and_repair_under_empty_workspace_cache(self):
        self.stage(True)
        self.primary.unlink()
        (self.root / "active").rmdir()
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "active/python").is_file())
        self.assertIn("saved_revision", result.stdout)
        self.assertNotIn("local-only", result.stdout)

    def test_damaged_script_restored_from_kit(self):
        self.stage()
        (self.root / "active/engine.py").write_text("raise SystemExit(42)")
        self.assertEqual(self.launch().returncode, 0)
        self.assertEqual(
            (self.root / "active/engine.py").read_bytes(),
            (self.root / "kit/engine.py").read_bytes(),
        )

    def test_untrusted_cache_refused(self):
        self.stage()
        (self.root / "kit/engine.py").write_text("raise SystemExit(42)")
        self.assertNotEqual(self.launch().returncode, 0)
        self.assertFalse((self.root / "active/engine.py").exists())

    def test_stopped_without_verified_python(self):
        self.stage(True)
        self.primary.unlink()
        (self.root / "kit/python").write_bytes(b"broken kit")
        self.assertNotEqual(self.launch().returncode, 0)
        self.assertFalse((self.root / "active/python").exists())

    def test_optional_pulse_repairs_pinned_curl_without_primary(self):
        source = Path("/usr/bin/python3").resolve()
        primary = self.home / "primary"
        shutil.copy(source, primary)
        fake = self.home / "synthetic-curl"
        fake.write_text(
            '#!/bin/bash\nif [[ "$2" == "--version" ]]; then echo "curl test";else printf "pulse-v1 sim-0|200";fi\n'
        )
        fake.chmod(0o700)
        self.root = prepare.provision(
            self.home,
            "sim-0",
            "fleet",
            "thread",
            primary,
            prepare.digest(primary),
            curl=fake,
            curl_sha=prepare.digest(fake),
        )
        primary.unlink()
        fake.unlink()
        origin = io.load(self.cfg / "agenthub.json")["origin"]
        (self.cfg / "fleet-pulse").write_text(
            "sim-0\n" + origin + "\n" + str(self.root / "active/curl") + "\n"
        )
        res = self.launch(
            "pulse", dict(HTTPS_PROXY="http" + "://connector.invalid:8888")
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((self.root / "active/curl").exists())

    def test_dry_run_untouched(self):
        self.stage()
        out = self.launch("tick", dict(HATCH_HOOK_DRY_RUN="1"))
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "SILENT"))
        self.assertFalse(list((self.root / "active").iterdir()))

    def test_digest_rejected_and_no_second_install(self):
        self.stage()
        with self.assertRaises(FileExistsError):
            prepare.provision(
                self.home,
                "sim-0",
                "team",
                "thread",
                self.primary,
                prepare.digest(self.primary),
            )
        with self.assertRaises(ValueError):
            prepare.tool(self.primary, "0" * 64)
