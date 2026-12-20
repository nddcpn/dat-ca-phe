"""Contract only. Keep the site's existing implementation private.
Use independent, owner-approved destinations and short I/O timeouts.
Calls can overlap. Deduplicate by event_id. Return an opaque receipt only
after delivery is confirmed for the requested role. Never ACK a chat here.
"""


def notify(event):
    # Existing generic sink. Opening, repeat and withdrawal are different phases.
    return None


def notify_role(role, event):
    if role not in ("operations", "lead") or event.get("destination_role") != role:
        raise ValueError("unroutable")
    # An unavailable sink keeps only this role pending.
    return None
