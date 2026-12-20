"""One-time staging in a NEW private disposable home. No network or hook registration."""

import argparse, hashlib, json, os, re, shlex, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent
sys.path[:0] = [str(HERE), str(SRC / "shared")]
import checkpoint


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def probe(p):
    result = subprocess.check_output(
        [
            str(p),
            "-ISB",
            "-c",
            "import sys,ssl,sqlite3,fcntl,hashlib,urllib.request,uuid;assert sys.version_info>=(3,11);print(sys.version.split()[0])",
        ],
        timeout=6,
        stderr=subprocess.DEVNULL,
        text=True,
    ).strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", result):
        raise ValueError("version")
    return result


def tool(path, expected):
    if not path or not path.is_absolute():
        raise ValueError("absolute executable required")
    pinned = path.resolve(strict=True)
    if not (
        pinned.is_file() and os.access(pinned, os.X_OK) and digest(pinned) == expected
    ):
        raise ValueError("approved executable required")
    return pinned


def provision(
    home,
    name,
    role,
    chat,
    primary,
    primary_sha,
    reserve=None,
    reserve_sha=None,
    curl=None,
    curl_sha=None,
):
    if not all(
        re.fullmatch(r"[A-Za-z0-9_-]{1,64}", v) for v in (name, chat)
    ) or role not in ("team", "fleet"):
        raise ValueError("scope")
    if (
        bool(reserve) != bool(reserve_sha)
        or bool(curl) != bool(curl_sha)
        or (curl and role != "fleet")
    ):
        raise ValueError("kit pairing")
    base = home / "workspace"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        base.is_symlink()
        or base.stat().st_uid != os.geteuid()
        or base.stat().st_mode & 0o022
    ):
        raise ValueError("workspace permissions")
    target = base / "agent-hub-recovery"
    if target.exists() or target.is_symlink():
        raise FileExistsError("already prepared")
    exe = tool(primary, primary_sha)
    settings = dict(
        agent=name,
        role=role,
        chat=chat,
        primary=str(exe),
        primary_hash=primary_sha,
        primary_version=probe(exe),
        reserve_hash="",
        reserve_version="",
        curl_hash="",
        pulse_hash="",
    )
    stage = Path(tempfile.mkdtemp(dir=base))
    try:
        kit = stage / "kit"
        kit.mkdir(mode=0o700)
        (stage / "active").mkdir(mode=0o700)
        checkpoint.initialize(stage / "data", name, chat)
        files = [
            HERE / "engine.py",
            HERE / "checkpoint.py",
            SRC / "hooks/poll_wake.py",
            SRC / "shared/beat_common.py",
            SRC / "shared/beat_runner.py",
        ]
        manifest = kit / "files.sha256"
        for f in files:
            shutil.copyfile(f, kit / f.name)
        manifest.write_text("".join(f"{digest(kit/f.name)}  {f.name}\n" for f in files))
        settings["manifest_hash"] = digest(manifest)
        if reserve:
            shutil.copyfile(tool(reserve, reserve_sha), kit / "python")
            (kit / "python").chmod(0o700)
            if digest(kit / "python") != reserve_sha:
                raise ValueError("kit mismatch")
            settings.update(
                reserve_hash=reserve_sha, reserve_version=probe(kit / "python")
            )
        if curl:
            shutil.copyfile(tool(curl, curl_sha), kit / "curl")
            (kit / "curl").chmod(0o700)
            if digest(kit / "curl") != curl_sha:
                raise ValueError("kit mismatch")
            cver = subprocess.check_output(
                [str(kit / "curl"), "-q", "--version"], timeout=4
            )
            if not cver.startswith(b"curl "):
                raise ValueError("unusable curl")
            shutil.copyfile(SRC / "fleet/fleet-pulse.sh", kit / "fleet-pulse.sh")
            settings.update(
                curl_hash=curl_sha, pulse_hash=digest(kit / "fleet-pulse.sh")
            )
        pins = "\n".join(f"readonly {k}={shlex.quote(v)}" for k, v in settings.items())
        guard = stage / "run.sh"
        guard.write_text((HERE / "bootstrap.sh").read_text().replace("# @PINS@", pins))
        guard.chmod(0o700)
        if curl:
            shutil.copyfile(HERE / "pulse.sh", stage / "pulse.sh")
            (stage / "pulse.sh").chmod(0o700)
        os.rename(stage, target)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return target


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--name", required=True)
    p.add_argument("--chat", required=True)
    p.add_argument("--role", required=True, choices=["team", "fleet"])
    for kind in ("primary", "reserve", "curl"):
        p.add_argument("--" + kind, type=Path, required=kind == "primary")
        p.add_argument("--" + kind + "-sha", required=kind == "primary")
    opts = p.parse_args()
    try:
        provision(home=Path.home(), **vars(opts))
    except Exception:
        raise SystemExit(
            "Preparation stopped. Check the new workspace, approved digests, runtime and permissions."
        )
    print("Staged offline. No hook was enabled.")


if __name__ == "__main__":
    main()
