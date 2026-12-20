"""Optional module for the private Hub process. No socket, no changes to /heartbeat."""

import re
import time


def install(hub, names):
    """Call once after the fleet registry loads. Opt in only disposable fleet-only members."""
    allowed = frozenset(names)
    if not allowed or any(not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", n) for n in allowed):
        raise ValueError("invalid pulse allowlist")
    with hub.lock, hub.db:
        if not allowed.issubset(hub.fleet_names):
            raise ValueError("unknown fleet member")
        hub.db.execute(
            "CREATE TABLE IF NOT EXISTS fleet_pulse(name TEXT PRIMARY KEY,seen INTEGER NOT NULL)"
        )
        hub.pulse_names = allowed


def receive(hub, who, peer, payload, team):
    """who comes from existing authenticated source mapping. Input name is a cross-check."""
    if not getattr(hub, "pulse_names", None):
        return 404, "disabled"
    if type(payload) is not dict or set(payload) != {"name"}:
        return 400, "invalid"
    with hub.lock, hub.db:
        current = hub.fleet_by_ip.get(peer, {})
        if (
            who in team
            or who not in hub.pulse_names
            or who not in hub.fleet_names
            or who != current.get("name")
            or payload["name"] != who
        ):
            return 403, "denied"
        now = int(time.time())
        hub.db.execute(
            "INSERT INTO fleet_pulse(name,seen) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET seen=excluded.seen",
            (who, now),
        )
    return 200, "pulse-v1 " + who


def route(handler, hub, who, team):
    """Use after authenticated identity, only for the exact POST /fleet/pulse path."""
    if handler.headers.get("Transfer-Encoding") is not None:
        handler.close_connection = True
        return handler._reply(400, "invalid", "text/plain")
    length = handler.headers.get("Content-Length", "")
    if not length.isdigit() or len(length) > 3 or not 0 < int(length) <= 128:
        handler.close_connection = True
        return handler._reply(400, "invalid", "text/plain")
    payload = handler._read_json()
    code, text = receive(hub, who, handler.client_address[0], payload, team)
    return handler._reply(code, text, "text/plain")
