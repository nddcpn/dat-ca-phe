"""Owner RO projection. No writes, no inference from read, done, or updated_ts."""

from datetime import datetime


def timed(value):
    try:
        d = datetime.fromisoformat(value)
        return d if d.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def attach(db, messages):
    if not messages:
        return messages
    by_id = {d["seq"]: d for d in messages}
    for d in messages:
        d.update(acked_at=None, replied_at=None, deliveries=None)
    columns = {r[1] for r in db.execute("PRAGMA table_info(recipients)")}
    if not {"seq", "recipient", "state"}.issubset(columns):
        return messages
    ack = "r.acked_at" if "acked_at" in columns else "NULL"
    marks = ",".join("?" for _ in messages)
    # A reply must be from this recipient and addressed back to this sender.
    # Batch the page before joining replies. No per-message SQL loop.
    query = f"""WITH first_reply AS (
            SELECT x.reply_to AS ref,x.sender AS responder,MIN(x.seq) AS reply_seq
            FROM messages x JOIN messages orig ON orig.seq=x.reply_to
            JOIN recipients back ON back.seq=x.seq AND back.recipient=orig.sender
            WHERE x.reply_to IN ({marks}) AND x.seq>x.reply_to
            GROUP BY x.reply_to,x.sender)
          SELECT r.seq,r.recipient,r.state,{ack},reply.ts
          FROM recipients r
          LEFT JOIN first_reply f ON f.ref=r.seq AND f.responder=r.recipient
          LEFT JOIN messages reply ON reply.seq=f.reply_seq
          WHERE r.seq IN ({marks}) ORDER BY r.seq,r.recipient"""
    for seq, recipient, state, stamp, reply in db.execute(query, tuple(by_id) * 2):
        d = by_id[seq]
        if d["deliveries"] is None:
            d["deliveries"] = []
        origin = timed(d["ts"])

        def valid(value):
            t = timed(value)
            return value if t and origin and t >= origin else None

        d["deliveries"].append(
            dict(
                recipient=recipient,
                state=state,
                acked_at=valid(stamp) if state in ("acked", "done") else None,
                replied_at=valid(reply),
            )
        )
    for d in messages:
        group = d["deliveries"]
        if not group:
            continue
        for field in ("acked_at", "replied_at"):
            if all(x[field] for x in group):
                d[field] = max((x[field] for x in group), key=timed)
    return messages
