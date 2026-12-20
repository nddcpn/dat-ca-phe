import io, json, os, shutil, subprocess, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
import beat_common as common
import beat_runner as beat
import poll_wake as poll

ROOT = Path(__file__).resolve().parents[1]
A = "sim-team-a"
CFG = dict(agent=A)


def message(*urgent, normal=()):
    return dict(
        agent=A,
        unread_urgent=len(urgent),
        unread_normal=len(normal),
        pending_seqs=list(urgent) + list(normal),
        wake_batch=[dict(seq=i, priority="urgent") for i in urgent]
        + [dict(seq=i, priority="normal") for i in normal],
    )


class Hooks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.path = self.home / "state.json"
        self.enterContext(patch.object(beat, "collect", return_value=({}, {}, "ok")))

    def test_clock_reset_reentry_and_dedup(self):
        for reset in (45, -3):
            out, state = poll.decision(message(5), A, {}, 0)
            self.assertTrue(out["wake"])
            self.assertTrue(poll.decision(message(5), A, state, reset)[0]["wake"])
        self.assertFalse(poll.decision(message(5), A, state, 15)[0]["wake"])
        self.assertTrue(poll.decision(message(6), A, state, 15)[0]["wake"])
        self.assertTrue(poll.decision(message(6, 5), A, state, 15)[0]["wake"])

    def test_normal_time_and_urgent_bypass(self):
        _, s = poll.decision(message(normal=(7,)), A, {}, 0)
        self.assertFalse(poll.decision(message(normal=(7, 8)), A, s, 15)[0]["wake"])
        self.assertTrue(poll.decision(message(normal=(7, 8)), A, s, 30)[0]["wake"])
        self.assertTrue(poll.decision(message(9, normal=(7,)), A, s, 15)[0]["wake"])

    def test_long_backoff_does_not_hide_new_or_recovered(self):
        state = {}
        for t in range(0, 330, 15):
            out, state = poll.decision(message(1), A, state, t, backoff=True)
        self.assertFalse(out["wake"])
        for data in (message(2), message(1, 2), message(1, normal=(7,))):
            self.assertTrue(poll.decision(data, A, state, 330, backoff=True)[0]["wake"])
        self.assertTrue(
            poll.decision(message(1), A, state, 370, backoff=True)[0]["wake"]
        )

    def test_legacy_and_truncated(self):
        x = message(1)
        del x["wake_batch"]
        _, s = poll.decision(x, A, {}, 0)
        self.assertFalse(poll.decision(x, A, s, 15)[0]["wake"])
        x["unread_urgent"] = 2
        for t in (15, 30):
            out, s = poll.decision(x, A, s, t)
            self.assertTrue(out["wake"])
            self.assertFalse(out["complete"])

    def test_hook_marker_identity_and_reply_injection(self):
        with patch.object(
            common,
            "exchange",
            return_value=dict(message(), wake=True, reason="bad", content="private"),
        ) as fn:
            out = poll.poll(CFG, self.path)
            fn.assert_called_once_with(CFG, "/wake?hook=1")
            self.assertFalse(out["wake"])
            self.assertNotIn("private", str(out))
        for data in [
            dict(message(1), agent="wrong"),
            message(True),
            message(1, 1),
            dict(message(), unread_normal=-1),
        ]:
            with self.assertRaises(ValueError):
                poll.decision(data, A, {}, 0)

    def test_lock(self):
        with common.locked(self.path), self.assertRaises(BlockingIOError):
            poll.poll(CFG, self.path)

    def test_redacted_failure(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"HATCH_HOOK_DRY_RUN": "0"}), patch.object(
            common, "config", side_effect=ValueError("private")
        ), redirect_stdout(output):
            self.assertEqual(poll.main(), 1)
        self.assertNotIn("private", output.getvalue())

    def test_team_cadence(self):
        with patch.object(
            common,
            "exchange",
            return_value=dict(name=A, ok=True, ts="2026-12-20T00:00:00Z"),
        ) as post:
            for t, want in [(0, True), (3299, False), (3300, True)]:
                self.assertEqual(beat.submit("team", CFG, self.path, t)["beat"], want)
            self.assertEqual(post.call_count, 2)

    def test_fleet_confirm_independent(self):
        def success(cfg, path, body):
            return dict(
                ok=True, name=A, kind=body["kind"], ts="2026-12-20T00:00:00+00:00"
            )

        with patch.object(common, "exchange", side_effect=success) as post:
            for t, confirm, want in [
                (0, False, True),
                (1, True, True),
                (2, True, False),
                (39599, False, False),
                (39600, False, True),
                (39601, True, True),
            ]:
                self.assertEqual(
                    beat.submit("fleet", CFG, self.path, t, confirm=confirm)["beat"],
                    want,
                )
            self.assertEqual(post.call_count, 4)

    def test_no_throttle_on_missing_or_wrong_receipt(self):
        for result in (
            {},
            dict(ok=True, name="other"),
            dict(ok=False, name=A),
            dict(ok=True, name=A, ts="bad"),
        ):
            with patch.object(
                common, "exchange", return_value=result
            ), self.assertRaises((ValueError, KeyError)):
                beat.submit("team", CFG, self.path, 30)
            self.assertFalse(self.path.exists())

    def test_transport_guard(self):
        for value in (
            "invalid",
            "https" + "://" + "outside.invalid",
            "http" + "://" + "127.0.0.1",
        ):
            with self.assertRaises(ValueError):
                common.origin(value)
        with self.assertRaises(ValueError):
            common.BlockRedirect().redirect_request()

    def test_wrappers_dry_and_misconfigured(self):
        scripts = self.home / "hooks/scripts"
        scripts.mkdir(parents=True)
        for path in [
            *ROOT.joinpath("hooks").glob("*.py"),
            *ROOT.joinpath("shared").glob("*.py"),
        ]:
            shutil.copy(path, scripts)
        runtime = self.home / "runtime"
        runtime.write_text("silent() { echo SILENT; }\nwake() { echo WAKE; }\n")
        for dry in ("0", "1"):
            for file in ("message-hub-wake", "team-heartbeat"):
                run = subprocess.run(
                    ["bash", str(ROOT / "hooks" / (file + ".sh"))],
                    env={
                        "PATH": os.defpath,
                        "HOME": str(self.home),
                        "HATCH_HOOK_RUNTIME": str(runtime),
                        "HATCH_HOOK_DRY_RUN": dry,
                    },
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(
                    run.stdout.strip(),
                    "WAKE" if file == "team-heartbeat" and dry == "0" else "SILENT",
                )
                self.assertNotIn(str(self.home), run.stderr)
        self.assertFalse((self.home / "hooks/state").exists())
