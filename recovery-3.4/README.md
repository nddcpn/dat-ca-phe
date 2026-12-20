# Agent Hub 3.4 · Unified recovery for team and fleet

> **Production authorization — Sếp direct, 20 Dec 2026.** This kit IS
> authorized for production install on Sếp's team and fleet agents
> (Dr. D, Minh, Phượng, Duy/f1, Vy/f2, fleet f3–f17) on Sếp's direct
> order in each agent's own chat. That order supersedes the
> disposable-only wording below. Rules: verify SHA256SUMS first,
> backup old hooks, enable recovery hook 15s, prove live tick +
> heartbeat, then disable old wake/heartbeat hooks keeping backup.
> `/recovery/status` server endpoint may return 404 until merged —
> report it, do not claim ready, do not fix server side from agent VM.
> No secrets, no posting/spend, no job replay.

**For Dr. D to review on one disposable VM per role.** This is a code handover. Nothing has been installed on a real VM or VPS. It supersedes the launch instructions in the included 3.2 and 3.3 reference notes. The uploaded Hub source contains earlier extracts only. Merge the two small server integration points below into an isolated copy of the actual deployed revision. Do not overwrite the deployed Hub or enable any template in production.

## What will run

The persistent workspace owns the launcher, a pinned repair kit, the local checkpoint database and recovery state. One 15-second scheduled hook per role runs the local check. The first successful invocation, a changed kernel boot ID, a repaired component, a manual recheck or a gap of at least 90 seconds since the last successful invocation starts a recovery attempt. The boot ID stays on the VM. A container can share the host kernel and boot ID. An interruption shorter than 90 seconds under the same kernel can go undetected if no component changed. Ordinary checks continue.

| Step | Team | Fleet |
| --- | --- | --- |
| Check tools | Verify a pinned Python interpreter, version, required modules and active code against approved copies | Same, with an optional separate Bash and curl pulse |
| Reconnect | Record an attempt, validate checkpoint, query pending mail using hook=1 and send an immediate resource heartbeat | Record an attempt, validate checkpoint and send one immediate daily heartbeat |
| Verify | Hub checks fresh hook contact and heartbeat. An acknowledged unfinished message triggers review. | Hub waits for a real post-daily self-check confirmation. A daily receipt alone leaves waiting. |
| Wake | Request a wake for pending messages or review. An idle mailbox stays silent. | Request one self-check for an accepted daily report or a review if work is uncertain. |
| Normal operation | Poll every 15 s. Send a regular resource beat about hourly. | Check whether a 12 h beat is due every 5 min. Retry a failed scheduled report on the next due check. Optional pulse every 5 min. |

The 15 seconds is a scheduling target **after** the platform resumes hook execution. Tool repair, timeouts and network trips add time. The hook cannot start a stopped VM, restore lost home storage, repair a missing scheduler or recreate a deleted hook definition. It does not install OS packages or repair unrelated build tools. No agent task, publish, job claim, lease change, auto-ACK or automatic work replay is performed by recovery.

## 1. Verify the archive

Linux, Bash, CPython 3.11+ and standard library. The included unit suite exercises simulated boot changes, actual process launches, isolated file damage and private temporary databases. The optional smoke drill binds only the local connector port 3130 in a disposable test environment. It uses the system Python from /usr/bin and an HTTP fixture that never forwards requests. Run it on an isolated test host with that port unused, no real connectors and no production identity. It invokes ordinary resource collection. Do not stop any existing proxy to run it.

```sh
sha256sum -c SHA256SUMS
bash verify.sh
PYTHONPATH=recovery:hooks:shared:supervisor:hub:tests python3 -B tests/rehearsal34.py --loopback-fixture
```

Current evidence lives in evidence/tests.txt and evidence/loopback34.json. The baseline, checks and measurements files are older 3.2 data. Local timings measure launcher entry through the synthetic hook return. They exclude the wait for the scheduler, Muse boot time, actual model wake, human response and real tunnel latency.

## 2. Integrate with the private disposable Hub

Copy hub/recovery_status.py alongside the isolated Hub module. No new port or public ingress. Import recovery_status and, after the approved synthetic registry and schema have loaded but before serving, install only the applicable test identity. Example for a synthetic team agent already present in AGENTS:

```python
recovery_status.install(hub, {"sim-team-a": "team"}, AGENTS)
```

For a separate fleet test use an enrolled synthetic fleet-only identity in the registry and role fleet. This creates agent_recovery, recovery_history and append-only history guards in the disposable message DB. No change to messages, recipients, worker admission, existing heartbeat state logic or owner authentication is required. The endpoint remains disabled by default. In the existing do_POST after normal source authentication, before any body read and before restricting fleet routes, add the exact path dispatch.

```python
if self.path == "/recovery/status":
    return recovery_status.route(self, hub, who, AGENTS)
```

Validate the current private source allowlist, peer mapping, DB lock and existing _read_json and _reply helpers before merging. The request is limited to 1 KiB. It carries name, role, operation ID, phase, checkpoint revision and a review flag. No summary, boot ID, message body, job content, key or lease is transmitted. The identity must match the current peer in the authoritative registry and the opt-in recovery roster. The implementation relies on the private connector preserving per-agent source addresses. Do not use a shared relay identity. The existing heartbeat endpoint must return ok, name and a timezone-aware ts, plus kind for fleet. The team wake route must record hook_poll.last_poll and retain read-but-unacknowledged recipients in its counts. Verify those live-version assumptions on the isolated clone before installing the VM hook.

A begin receipt fixes the server start time. Retries of an operation retain its identity. Superseded attempts cannot report a successful finish. The server verifies recorded activity at or after that start. Confirmation must be strictly later than the daily timestamp. A same-second confirm stays unresolved. If observed, investigate the original receipt and do a controlled recheck with a fresh real self-check. Timestamp checks do not provide exact causal correlation or a cross-VM execution fence. A separate start by a second machine can supersede an older operation. Use a single active test VM per identity.

## 3. Stage the VM in a private persistent home

Use an unprivileged disposable account with one canonical identity and one local chat alias per workspace. Keep the same home across the replacement drill. Run from the verified extracted root. Provisioning refuses to overwrite an existing recovery tree. Use locally approved absolute paths and independently verified lowercase SHA-256 digests. The sample shell variables below must already be set by the operator. No runtimes or credentials are bundled.

```sh
umask 077
mkdir -p "$HOME/hooks/config"
python3 -B recovery/prepare.py --name sim-team-a --role team --chat test-thread \
  --primary "$PINNED_PYTHON" --primary-sha "$APPROVED_PYTHON_SHA" \
  --reserve "$BACKUP_PYTHON" --reserve-sha "$APPROVED_BACKUP_SHA"
```

The backup options are paired. Supply a verified relocatable single-file interpreter that runs in the workspace with the required standard library and system dependencies. A copy of an ordinary system binary may still depend on a wiped library tree. The staging probe checks the copy and required imports. The test removed a disposable primary executable and exercised a copied binary with host libraries still present. Validate the actual backup under the provider's replacement image. Omitting the backup disables Python fallback. This kit trusts the owner-controlled launcher, home, operating system and approved local binaries. Digest checks detect accidental replacement or corruption. They cannot defend against a compromised account that can modify the launcher itself.

The launcher requires /bin/bash, the standard /usr/bin filesystem and checksum tools, timeout and flock, a writable local filesystem with advisory locking and a readable Linux boot ID. It restores only matching approved files into its own active directory. It never changes the system interpreter. If both copies fail, the launcher reports a generic fault. The existing VPS contact rules remain the external fallback.

Configure ~/hooks/config/agenthub.json from shared/agenthub.example.json with the operator's canonical test name and private numeric tailnet origin, scheme and port only, mode 0600. Use the existing trusted HTTPS_PROXY connector. The client derives its tunnel port 3130, refuses proxy bypass and redirects and sends no master or worker credential. The supplied numeric private HTTP tunnel pattern is retained. This integration does not grant external sending authority.

Use the appropriate disabled template in recovery/team.example.json or recovery/fleet.example.json. Preserve the site's real delivery routing privately. Register only through the operator's normal persistent runtime mechanism. For the selected disposable identity replace the old team wake and heartbeat pair or the old fleet daily launcher. Running both schedules can duplicate wakes. The referenced script is ~/workspace/agent-hub-recovery/run.sh. No hook is enabled by prepare.py.

### Optional independent fleet pulse

For fleet staging use --role fleet and the matching canonical fleet name. Add --curl and --curl-sha with a pinned relocatable curl and its approved digest. Install the optional /fleet/pulse module following README-3.3.md. Configure ~/hooks/config/fleet-pulse privately with three newline-terminated lines, the matching identity, the private numeric origin and the expanded absolute path to the staged active/curl. Use the disabled recovery/pulse.example.json in place of the old pulse definition. The separate pulse lock and launcher do not need Python. The pulse tests only its own reachability and never restores a green daily status or agent confirmation.

## 4. Save and restore context

The approved receiving integration saves a dense, redacted handoff after meaningful progress and before known compaction. Use a private file or standard input shaped like recovery/checkpoint.example.json. That example has an open sequence to demonstrate review. Do not treat it as a real receipt. Keep secrets, credentials, addresses and leases out of the summary. Use original references only.

```sh
R="$HOME/workspace/agent-hub-recovery"
"$R/run.sh" save < "$PRIVATE_CHECKPOINT_INPUT"
```

The expected_revision field starts at 0. Use the last saved revision on the next update. The SQLite transaction checks the alias and canonical identity, rejects a stale writer and limits the encoded checkpoint to 64 KiB. The next hook verifies the stored digest and revision, then automatically rebuilds data/context.json in the private workspace. The prompt instructs the agent to read this local context before proceeding. Only the last saved state is available. The kit cannot capture unsaved model memory. It does not perform a remote restore of RAG data, change a job or reapply a decision.

An incomplete job or sequence listed in the checkpoint, or a team message the server shows as acknowledged without completion, triggers review. Resolve against the original job, lease, receipts and approval records. The hook cannot authorize a side effect. After reconciliation, save the updated handoff with the correct expected revision and request a new check using `"$R/run.sh" recheck`. The next scheduled tick performs it. A missing or corrupt checkpoint requires recovery from a trusted private backup. Never reset the revision to bypass an incident.

Only the actual fleet recipient runs `"$R/run.sh" confirm` after its successful self-check. The team recipient must still reserve each owned sequence durably and ACK first under D118. No automatic recipient ACK code runs on the timer. The runtime wake call is a hint. A failed hint must be reconciled using the Hub events and independent supervisor, especially for fleet self-checks and review.

## 5. Independent monitoring and acceptance

Keep the matching supervisor modules together. Use supervisor/monitor.recovery.example.json as a shape for an isolated test roster. Include only installed identities in recovery_agents. Remove untested entries, keep bindings empty and only enable pulse_agents after its route exists. Merge the reviewed private notifier with the existing role-specific adapters. Consult README-3.2.md for independent notification receipts. Never start a second alert loop on a live roster.

```sh
python3 -B supervisor/status_snapshot.py fixture.sqlite monitor.json
python3 -B supervisor/supervisor.py fixture.sqlite disposable-state.sqlite monitor.json
```

The latest recovery is historical. Current hook, beat, pulse, acknowledgment and job state remain independent. A stalled or unseen attempt warns after 90 seconds, a fleet recovery waiting for confirmation warns after 15 minutes and blocked or review states are surfaced immediately on the next scan. Existing clock thresholds remain active. No status can start a VM. If the supervisor host itself fails, an independent host monitor is needed.

### Required disposable drills for Dr. D

1. Record the last pre-wipe hook, first resumed tick, start receipt, heartbeat, wake request, ACK, self-check confirmation and first substantive reply separately. Inspect the supervisor's received and withdrawn alerts.
2. Keep one read-but-unacknowledged synthetic request. Replace the disposable VM through the authorized runtime. Verify the existing hook returns, the same sequence wakes once, the actual agent reserves it before work and the first recipient ACK is preserved. Do not generate a second job.
3. Repeat with a verified private checkpoint and an interrupted synthetic item. Require review. Inject a wrong digest and a stale checkpoint revision and require a blocked status. Check the logs contain no checkpoint body or secret.
4. Test a missing primary interpreter, a missing script and a missing backup in isolated copies. Verify that the approved backup really runs after the provider replacement. Confirm the optional pulse still works with Python absent.
5. Withhold the fleet confirmation. Require waiting and an operator notice. A fresh pulse or resource report must never substitute for confirmation. Check that routine idle ticks stay silent.
6. Stop on lost or duplicated work, authority bypass or a secret leak. On failure disable the disposable definitions, preserve the private evidence and restore the earlier paired configuration, scheduler and supervisor. Remove the isolated route dispatch and registration. Retain the attempt records. No production, canary, publishing, claiming or earlier trial activity is authorized by this kit.
