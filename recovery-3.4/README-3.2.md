# Agent Hub beats 3.2 · Dr. D review

**Disposable candidate for the 20 December hooks and supervisor.** Source ZIP SHA-256 is ed523806f9172aa3ab6982736fb4f1709d7ca103d9ae493a6a5ce9997b635562. This review used the actual 15 supplied files. No deployment, Muse control, production database, worker claim, fleet stop, job transfer, credential change or trial execution is included.

## Findings from the supplied copy

| File | Finding | Change |
| --- | --- | --- |
| hooks/message-hub-wake.sh | It calls plain /wake. A server that requires the hook marker will see no hook contact. | Request /wake?hook=1. The deployed marker behavior still needs a disposable check. |
| hooks/message-hub-wake.json | The prompt asks for done after work. It omits the D118 custody step. | Require recipient verification, durable reservation, confirmed ACK before work, linked reply when needed and done after completion. |
| hooks/poll_wake.py | Every nonzero urgent count wakes the model on every poll. The old one-minute setting runs from the previous wake, so the first idle message can wake immediately. | Track outstanding IDs, run the first urgent wake immediately, retry an unchanged set after 45 seconds and bypass cooldown for a new urgent ID. New normal items batch up to 30 seconds from the last wake, identical normal retries wait 60 seconds. |
| hooks/team-heartbeat.sh | Both streams are suppressed and failed requests return success. | Keep healthy and throttled calls silent. A failed team submission requests one diagnostic wake for that invocation. |
| fleet/fleet-heartbeat.py | The same 11-hour guard applies to daily and confirm unless forced. | Keep daily cadence independent. Allow one non-forced confirmation per locally recorded daily success, even one second later. |
| supervisor/supervisor.py | An invalid poll date skips the agent's ACK checks. The original code has no explicit dual-destination rule. | Independent clocks, batch queries, two durable role events per overdue urgent sequence, one receipt per role. |
| supervisor/supervisor_loop.py | Synchronous delivery can block subsequent scans. | Scan every 15 seconds independently of three delivery threads. Recheck open events immediately before dispatch. |
| Supplied RO snippet | It treats updated_ts as ACK, first recipient as everyone, and any linked message as a reply. | Read actual acked_at and keep one row per recipient. A valid linked reply comes from that recipient back to the sender. Aggregate times remain null until every recipient has evidence. |

## Verify first

Use Linux with Python 3.12 and Bash. No package installs or service starts are needed. In a new unpacked directory run the following.

```sh
sha256sum -c SHA256SUMS
bash verify.sh
export PYTHONPATH=hooks:shared:supervisor:hub:tests
python3 -B tests/measure.py
python3 -B tests/compare_original.py ../AgentHub-beats-sanitized-2026-12-20.zip
```

The final command is optional. It verifies the original archive hash and exercises just the reviewed decision function. Local evidence is in evidence/. The handler extract and schema are from 19 December. The uploaded RO patch snippet is superseded here. No Hub server or full owner backend is included for replacement.

## Disposable integration order

1. **Single synthetic team identity.** Preserve a copy of the current private configuration, delivery targets, scripts, supervisor state and hook state on the operator host. Use separate disposable directories, databases and an isolated test inbox. Keep the existing production service running unchanged. Use only authorized private destinations for alerts.
2. **Runtime layout.** Place shared/beat_common.py and shared/beat_runner.py beside each Python entry point. The team wrapper now expects poll_wake.py and team-heartbeat.py in the same ~/hooks/scripts directory as the two shell files. Give the shell files execute permission. Merge the definition changes into the existing two JSON definitions, preserving local chat destinations, identity and runtime-managed fields. Never import the placeholder CHAT_ID. Keep the original hook intervals of 15 and 3600 seconds. The fleet launcher should continue its 12-hour schedule and read the existing beat field. Check its handling of a nonzero exit before rollout.
3. **Local configuration.** Copy shared/agenthub.example.json to ~/hooks/config/agenthub.json, owned by the runtime account with mode 0600. The operator fills agent with its canonical Hub identity and origin with the existing numeric tailnet origin including scheme and port, without path or credentials. Only the existing numeric private carrier range is accepted. Reuse the runtime HTTPS_PROXY connector with port 3130. Proxy bypass and redirects fail closed. No Basic or Bearer credentials belong on these hooks. The supplied HTTP-over-tunnel transport is preserved for these two routes only. Real connector behavior is untested here.
4. **Hub verification.** Run one actual disposable hook poll. Confirm the route records a new hook_poll.last_poll for the expected identity. Check that an ordinary UI fetch does not advance it. Verify that unread and read-but-unacked remain pending, recipient ACK writes immutable first acked_at with receipt audit, and done preserves it. Check a matching recipient reply with reply_to. The remote 20 December handler was absent. If any check fails, hold the change and obtain the deployed handler. Do not overwrite that handler with the older extract.
5. **Supervisor.** Keep the approved service unit and local values. Deploy clocks.py, status_snapshot.py, supervisor.py and supervisor_loop.py together in the disposable service directory. Merge monitor.clocks.example.json with a trusted test roster. Only team identities go under agents. Put enrolled fleet-only identities in fleet. Dual identities belong in team once. Do not use all historical fleet DB rows as the roster. Omitting the fleet field retains the legacy ACK/contact-only mode. Keep bindings empty and omit the optional agent DB for a communication-only test. The supplied service references an optional staging job DB. This package does not rely on it.
6. **Notification adapter.** Preserve the local site_notifier implementation. Add notify_role(role,event) as in supervisor/site_notifier.example.py. Map operations and lead independently to the two approved recipients. Support open, repeat and withdrawn, deduplicate by event_id and return a short opaque receipt after confirmation only. Use a separate, bounded connection per call and a timeout shorter than a scan interval. The generic notify function must not turn the 30-second warning into another dual escalation. Missing role adapters leave events pending. A stuck adapter blocks its own delivery class until it returns. Monitor the service, notice backlog and scan-failure logs independently. A withdrawal is a status change, never a task completion.
7. **Read-only service.** Place hub/delivery_fields.py beside a scratch copy of owner_readonly.py. Only for the exact clean uploaded copy, run the commands below inside the extracted candidate directory with the scratch copy in ro-scratch. If the deployed source differs, merge attach(c,out) into its messages function manually under one read transaction, removing the old timestamp inference. Preserve the existing signature checks, authorization and routing. The patch does not change any owner authority or expose a new public route.

```sh
patch --dry-run --fuzz=0 -d ro-scratch -p1 < hub/owner_readonly.patch
patch --fuzz=0 -d ro-scratch -p1 < hub/owner_readonly.patch
python3 -B supervisor/status_snapshot.py fixture.sqlite supervisor/monitor.clocks.example.json
```

Use the JSON snapshot only on the trusted host behind the existing authorized read-only service. No PC or APK code is included. Show unavailable for missing sources, stale snapshots, invalid time and unknown identity. Never convert failed reads to Messages 0. Counts of messages, unread deliveries and pending ACKs have different meanings. Preserve client and server compatibility when adding the per-recipient deliveries field.

## Acceptance before any rollout

| Inject on the disposable lane | Required observation |
| --- | --- |
| Beat arrives while the poller is stopped | Beat fresh, hook missing at 45 s, operator notice at 60 s. The scan can add up to 15 s under normal scheduling. No claim of a dead VM. |
| Poll stays current while the hourly beat stops | Hook recent, team beat stale after 2 h. Ordinary route traffic cannot refresh the beat. |
| Fleet boundary and missing record | Last fleet beat younger than 36 h is active, exactly 36 h is stale. Unseen remains unknown. Daily and confirmation ages are separate. Same-second order is unresolved. |
| Read an urgent message without ACK | 30 s warning, 60 s escalation to both roles even with a healthy poll. Confirm one destination, restart the disposable supervisor, verify only the other is pending. |
| Send new urgent while another is pending | Wake at next successful poll. Verify canonical recipient, durable custody and signed-in recipient ACK before work. No duplicate execution. |
| Stop listener and restart through runtime | Existing pending sequence resurfaces. No auto-ACK, automatic reroute or VM boot. Verify recovery of prior reservations separately. |
| Mark done later or reply to a different person | First ACK timestamp remains unchanged. Wrong-recipient reply cannot count. Check UI with populated, empty, reopened and restored fixtures. |

**Performance interpretation.** One synthetic hour with a healthy listener and the same unacknowledged urgent ID gave 240 wake requests originally, 80 with the new default and 18 with optional retry_backoff enabled. Optional delays are 45, 60, 120 and then 240 seconds. Leave this off until both escalation destinations work. The longer delay applies to unchanged urgent work and can slow its next retry. A new urgent, an incomplete page or a 45-second poll gap bypasses suppression. This is a reduction in repeated wake requests. No measured model savings or live delivery speedup follows from the count.

At five team identities the message-DB read count for one snapshot fell from ten SELECTs to four, including both beat sources. At 100 synthetic team identities it fell from 200 to four. This measures SQL statement count only. Measure end-to-end send to recipient ACK and first useful linked reply separately on matched traffic. Include missing deliveries, duplicate executions, alert receipt times and blocked hooks. Treat lost or duplicated work, approval bypass and exposed secrets as stop conditions.

**Limits and rollback.** The runtime wake command is a hint. State records an attempted wake before runtime dispatch. The receiving handler must implement durable reservation and ACK verification. Prompt text alone cannot enforce either. The poller uses a host-local lock and atomic state files. Concurrent replacement VMs still require server-side deduplication. The fleet script tracks the local daily receipt, with no server-side idempotency guarantee after an ambiguous send. The monitor cannot reboot a VM or infer wipe duration from a missing poll. To roll back, stop only disposable components, retain evidence and pending reservations, restore paired prior scripts, configuration and compatible local state, then reconcile pending receipts before resuming. No Hub DB migration is requested.
