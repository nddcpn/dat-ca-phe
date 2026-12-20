"""Linux hook utilities. Stage this module beside the hook scripts."""

from contextlib import contextmanager
import fcntl
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib import request, parse


def config():
    path = Path.home() / "hooks/config/agenthub.json"
    if path.stat().st_mode & 0o077 or path.stat().st_uid != os.geteuid():
        raise ValueError("config permissions")
    cfg = json.loads(path.read_text())
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cfg["agent"]):
        raise ValueError("identity")
    origin(cfg["origin"])
    return cfg


def origin(value):
    # Only the existing tailnet IPv4 transport. No arbitrary hostnames or redirects.
    u = parse.urlsplit(value)
    ip = ipaddress.IPv4Address(u.hostname)
    if (
        int(ip) >> 22 != 0b0110010001
        or u.scheme not in ("http", "https")
        or u.username is not None
        or u.password is not None
        or u.query
        or u.fragment
        or u.path not in ("", "/")
        or u.port == 0
    ):
        raise ValueError("private origin required")
    return value.rstrip("/")


class BlockRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect refused")


def exchange(cfg, path, body=None):
    if path not in ("/wake?hook=1", "/heartbeat", "/recovery/status"):
        raise ValueError("unknown route")
    proxy = parse.urlsplit(os.environ["HTTPS_PROXY"])
    if (
        proxy.scheme not in ("http", "https")
        or not proxy.hostname
        or proxy.query
        or proxy.fragment
    ):
        raise ValueError("proxy config")
    # Use the established tunnel or fail closed if bypassed.
    host = proxy.hostname
    if ":" in host:
        host = "[" + host + "]"
    auth = proxy.netloc.rpartition("@")[0]
    tunnel = parse.urlunsplit(
        (proxy.scheme, (auth + "@" if auth else "") + host + ":3130", "", "", "")
    )
    client = request.build_opener(
        request.ProxyHandler({"http": tunnel, "https": tunnel}), BlockRedirect()
    )
    req = request.Request(
        origin(cfg["origin"]) + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    )
    if request.proxy_bypass(req.host):
        raise ValueError("proxy bypass refused")
    with client.open(req, timeout=8) as response:
        if response.status != 200:
            raise ValueError("request failed")
        raw = response.read(65537)
        if len(raw) > 65536:
            raise ValueError("oversize response")
        result = json.loads(raw)
        if type(result) is not dict:
            raise ValueError("invalid response")
        return result


@contextmanager
def locked(path):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(str(path) + ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def load(path):
    try:
        value = json.loads(Path(path).read_text())
        if type(value) is dict:
            return value
    except (FileNotFoundError, ValueError):
        pass
    return {}


def save(path, data):
    path = Path(path)
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        d = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)
    finally:
        Path(name).unlink(missing_ok=True)


def recent(stamp, now, ttl):
    return (
        type(stamp) in (int, float) and math.isfinite(stamp) and 0 <= now - stamp < ttl
    )
