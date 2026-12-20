"""Persistent owner-controlled handoff. Never deserialize executable objects or run instructions."""

import hashlib, json, os, re, sqlite3
from contextlib import closing
from pathlib import Path
import beat_common as io

LIMIT = 65536


def encode(doc):
    return json.dumps(
        doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def validate(doc, agent, chat):
    if type(doc) is not dict or set(doc) != {
        "agent",
        "chat",
        "revision",
        "summary",
        "open_seqs",
        "open_jobs",
    }:
        raise ValueError("shape")
    if doc["agent"] != agent or doc["chat"] != chat:
        raise ValueError("scope")
    if type(doc["revision"]) is not int or not 0 <= doc["revision"] < 2**63:
        raise ValueError("revision")
    if not isinstance(doc["summary"], str) or len(encode(doc)) > LIMIT:
        raise ValueError("size")
    for key in ("open_seqs", "open_jobs"):
        refs = doc[key]
        if (
            not isinstance(refs, list)
            or len(refs) > 500
            or any(type(x) is not int or not 0 < x < 2**63 for x in refs)
            or len(set(refs)) != len(refs)
        ):
            raise ValueError("refs")
    return doc


def initialize(root, agent, chat):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "checkpoint.db"
    with path.open("xb"):
        pass
    os.chmod(path, 0o600)
    seed = validate(
        dict(
            agent=agent, chat=chat, revision=0, summary="", open_seqs=[], open_jobs=[]
        ),
        agent,
        chat,
    )
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE checkpoint(id INTEGER PRIMARY KEY CHECK(id=1),body BLOB NOT NULL,digest TEXT NOT NULL)"
        )
        body = encode(seed)
        db.execute(
            "INSERT INTO checkpoint VALUES(1,?,?)",
            (body, hashlib.sha256(body).hexdigest()),
        )


def connect(root):
    p = root / "checkpoint.db"
    if (
        p.is_symlink()
        or not p.is_file()
        or p.stat().st_uid != os.geteuid()
        or p.stat().st_mode & 0o077
    ):
        raise ValueError("missing or unsafe checkpoint")
    db = sqlite3.connect(p.resolve().as_uri() + "?mode=rw", uri=True, timeout=3)
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def read(db, agent, chat):
    body, digest = db.execute(
        "SELECT body,digest FROM checkpoint WHERE id=1"
    ).fetchone()
    if len(body) > LIMIT or hashlib.sha256(body).hexdigest() != digest:
        raise ValueError("integrity")
    return validate(json.loads(body), agent, chat)


def save(root, agent, chat, update):
    if not isinstance(update, dict) or set(update) != {
        "agent",
        "chat",
        "expected_revision",
        "summary",
        "open_seqs",
        "open_jobs",
    }:
        raise ValueError("invalid update")
    doc = dict(update)
    expected = doc.pop("expected_revision")
    with closing(connect(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        prior = read(db, agent, chat)
        if type(expected) is not int or expected != prior["revision"]:
            raise ValueError("stale checkpoint")
        doc["revision"] = expected + 1
        body = encode(validate(doc, agent, chat))
        db.execute(
            "UPDATE checkpoint SET body=?,digest=? WHERE id=1",
            (body, hashlib.sha256(body).hexdigest()),
        )
    return doc["revision"]


def restore(root, agent, chat):
    target = root / "context.json"
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("unsafe target")
    try:
        with closing(connect(root)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            doc = read(db, agent, chat)
            if (
                not target.exists()
                or target.stat().st_mode & 0o077
                or target.read_bytes() != json.dumps(doc, allow_nan=False).encode()
            ):
                io.save(target, doc)
            if json.loads(target.read_bytes()) != doc:
                raise ValueError("projection")
            return doc
    except Exception:
        # The projection is disposable. Never use a stale projection in a blocked run.
        target.unlink(missing_ok=True)
        raise
