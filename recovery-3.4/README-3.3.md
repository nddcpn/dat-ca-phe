# Agent Hub Fleet Watch 3.3 · Dr. D review

Disposable candidate based on Beats 3.2 and the sanitized 20 December attachment. No VM access, external sends, Hub installation, real claiming, or production changes. Includes the prior 3.2 code for reference. Only merge the indicated pieces into an isolated test setup. No client databases or public listeners.

## Start with the existing Hub

1. Run the verification below. Use a separate supervisor state file and synthetic roster. Preserve active incident receipts and deployment configuration separately. The 3.2 guide describes the authorized source mapping and notification adapters. Keep the existing private site notifier. The bundled example deliberately sends nothing.
2. Copy the supervisor Python modules together, including fleet_watch.py. Start from the reviewed roster. Set watch_fleet to the canonical fleet-only test names to monitor, and pulse_agents to an empty list. Keep team identities in agents only. The roster example uses synthetic IDs and shows a later optional pulse rollout. Use a test notification sink. Never monitor an entire deployment based on the sample.
3. The supervisor reads the existing fleet timestamps on its 15-second scan. It warns at 12 h 15 min without the regular report. It flags missing confirmation 15 min after a report. Equal timestamps are ambiguous at one-second precision. A missing report timestamp is unknown. An overdue report takes priority over an old missing confirmation. The independent 36 h stale definition stays intact. Approved destinations must handle open, repeat and withdrawn events idempotently. Early warnings repeat hourly after a receipt. Unconfirmed notifications retain their event ID. Use bounded timeouts and alert on scan failures.
4. Run the CLI with the existing sanitized test DB and configuration. The snapshot separates daily_age_s, confirm_age_s, confirmation, beat and issues. Only the host should read the DB. Use the approved read-only service for app display.

```sh
sha256sum -c SHA256SUMS
bash verify.sh
python3 -B supervisor/status_snapshot.py fixture.sqlite monitor.json
python3 -B supervisor/supervisor.py fixture.sqlite disposable-notices.sqlite monitor.json
```

## Retry a failed report without waiting another 12 hours

On one disposable identity replace its test daily launcher. Never run the old and new schedules together. Place fleet/fleet-heartbeat.py, fleet/fleet-daily-hook.sh, shared/beat_runner.py and shared/beat_common.py in ~/hooks/scripts/ with the shell file executable. Use the 3.2 private config format for ~/hooks/config/agenthub.json. Store the pinned absolute Python executable path on one newline-terminated line in ~/hooks/config/fleet-python. Keep all local config private, mode 0600. Copy the existing trusted runtime delivery target and local self-check instruction into a private copy of fleet/fleet-daily.example.json. Verify it with the operator before enabling the disposable definition.

The scheduler checks every five minutes. The --scheduled flag skips network checks until 12 hours since the last accepted daily report. An unsuccessful attempt leaves the timer due, so the next invocation retries. One successful, matching daily receipt requests a self-check wake. Only the real recipient should run fleet-heartbeat.py --confirm after self-check. The wrapper cannot establish that the model ran. If a receipt was lost, repeating the report may update the Hub twice because the supplied heartbeat route has no request ID. Confirmation is inferred by sequence of timestamps and cannot prove correlation with a particular wake. Never use confirmation as a chat ACK.

## Optional five-minute pulse

This independent signal needs a small Hub integration. Leave it disabled until review. It never changes fleet.last_seen, last_daily_ts, last_confirm_ts, hook_poll, tasks, jobs or messages. It adds a small table for the last server receipt per enabled identity. No new port, secret or authentication scheme. Use the existing private, source-authenticated listener. Do not enable behind a relay that collapses identities.

Place hub/fleet_pulse.py beside the scratch Hub module. Import fleet_pulse in the Hub. After Hub construction and registry loading, before serving requests, install an explicit test-only allowlist.

```python
fleet_pulse.install(hub, ["sim-fleet-01"])
```

In the existing do_POST handler, immediately after its normal source identity check and before it consumes the JSON body or rejects fleet-only requests, add this exact path dispatch.

```python
if self.path == "/fleet/pulse":
    return fleet_pulse.route(self, hub, who, AGENTS)
```

The code expects the supplied handler conventions for _read_json, _reply and client_address, as well as the Hub lock, SQLite connection and fleet registry. The peer address must match the current registered identity. The name in the body is only a consistency check. Team IDs are rejected. Compare with the deployed 20 December source before merging. The full deployed handler was absent from the attachment. No replacement Hub is supplied.

For that one identity add the two fleet pulse shell scripts to ~/hooks/scripts/. Put three lines in the private, locally maintained ~/hooks/config/fleet-pulse file, in order.

1. Canonical test name, matching the Hub mapping.
2. Existing private numeric tailnet origin with scheme and port only.
3. Absolute path to the operator-verified curl binary.

Verify Bash, curl, the runtime connector environment and persistent home after an actual disposable replacement. Only the configured executables should be trusted. Protect the scripts and curl path against modification. The pulse uses the existing connector with port 3130 and no redirects. A proxy address with an explicit port is required. Enable the local copy of fleet-pulse.example.json for the selected test identity, then add it to pulse_agents. One five-minute pulse is 288 private requests a day per VM. It runs without Python and never requests an AI wake.

After 15 minutes without a pulse, the next scan raises fleet_pulse_missing. A never-seen identity gets a 15-minute grace from its first monitored scan and then fleet_pulse_unknown. A missing table yields pulse_source_unavailable. Pulse success only proves that the script reached the Hub at that instant. A recent pulse and overdue regular report point to the daily script, interpreter, receipt checks or schedule. A recent daily report with no later confirm points to self-check or confirmation delivery. Missing pulses do not establish the cause. Check scheduler, proxy, VM and service separately. A Hub or VPS outage needs monitoring outside that host.

## Disposable drills

- Drop one report response. Confirm retry on the next five-minute tick and no immediate synthetic confirmation.
- Suppress the self-check. Confirm a missing-confirmation incident at 15 minutes and check the actual operator receipt.
- Disable Python in the test environment only. Verify a real pulse can still arrive while the regular report remains due.
- Stop the pulse schedule. Confirm the missing-pulse incident at 15 minutes plus scan delay. Resume it and confirm the correct withdrawal. Other incidents must remain.
- Verify a successful pulse cannot refresh a fleet member older than 36 hours. A different identity, a team member or a response with a wrong name must fail.
- Rehearse a real disposable VM replacement. Confirm the scheduler returns and the workspace survives. The next successful scheduled tick can run the pulse. No boot control or guarantee of recovery is available.

Rollback by disabling the disposable hooks, restoring the previous scripts and schedule together, and removing only the added route and its installation call from the disposable build. Restore the reviewed supervisor configuration and preserve the outbox, reservation history and evidence. No database deletion is required. No real VM, provider, connector or model has been tested here.

The evidence directory contains the current 41-test run. The baseline, measurements and checks files document earlier 3.2 work only.
