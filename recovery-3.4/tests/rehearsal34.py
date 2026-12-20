"""Optional Linux smoke drill with a temporary loopback-only proxy stub. No forwarding."""

import json, os, tempfile, subprocess, time, threading, sys
from pathlib import Path
from urllib.parse import urlsplit
from http.server import HTTPServer, BaseHTTPRequestHandler
import prepare
from test_recovery34 import System
from fixture import stamp


def drill(role):
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        s = System(home, role)
        if role == "team":
            s.add("read")

        class Proxy(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_path(self):
                url = urlsplit(self.path)
                if url.hostname != sentinel:
                    raise ValueError("unexpected local input")
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length)) if length else None
                s.now = int(time.time())
                response = json.dumps(
                    s.exchange(
                        None, url.path + ("?" + url.query if url.query else ""), data
                    )
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

            do_POST = do_GET = handle_path

        sentinel = ".".join(map(str, (100, 64, 0, 2)))
        loop = ".".join(map(str, (127, 0, 0, 1)))
        server = HTTPServer((loop, 3130), Proxy)
        try:
            cfg = home / "hooks/config"
            cfg.mkdir(parents=True)
            settings = cfg / "agenthub.json"
            settings.write_text(
                json.dumps(
                    dict(agent=s.name, origin="http" + "://" + sentinel + ":7788")
                )
            )
            settings.chmod(0o600)
            runtime = home / "stub"
            runtime.write_text(
                'wake() { echo "WAKE $2"; }\nsilent() { echo SILENT; }\n'
            )
            env = dict(
                HOME=str(home),
                HATCH_HOOK_RUNTIME=str(runtime),
                PATH=os.defpath,
                HTTPS_PROXY="http" + "://" + loop + ":3130",
            )
            py = Path("/usr/bin/python3").resolve()
            root = prepare.provision(
                home, s.name, role, "thread", py, prepare.digest(py)
            )

            def call(mode="tick"):
                started = time.monotonic()
                child = subprocess.Popen(
                    ["/bin/bash", str(root / "run.sh"), mode],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                server.timeout = 0.05
                while child.poll() is None:
                    if time.monotonic() - started > 60:
                        child.kill()
                        child.wait()
                        raise RuntimeError("hook timeout")
                    server.handle_request()
                value, err = child.communicate()
                if child.returncode:
                    raise RuntimeError("hook failed")
                return value.strip(), round((time.monotonic() - started) * 1000)

            first, duration = call()
            assert first.startswith("WAKE"), "expected wake"
            second, _ = call()
            assert second == "SILENT", "unexpected duplicate"
            if role == "team":
                assert "mail" in first
                with s.db:
                    s.db.execute("UPDATE recipients SET state='done'")
                (root / "active/engine.py").unlink()
                idle, _ = call()
                assert idle == "SILENT" and (root / "active/engine.py").is_file()
            else:
                assert "fleet-self-check" in first and s.log()[-1] == "waiting"
                time.sleep(1.1)
                call("confirm")
            assert s.log()[-1] == "ready"
            return dict(
                role=role,
                first_tick_ms=duration,
                initial_hint=json.loads(first.split(" ", 1)[1])["reason"],
                next_tick=second,
                transitions=s.log(),
            )
        finally:
            server.server_close()
            s.db.close()


if __name__ == "__main__":
    if sys.argv[1:] != ["--loopback-fixture"]:
        raise SystemExit("Specify --loopback-fixture on an isolated host")
    print(
        json.dumps(
            dict(
                environment="loopback stub, synthetic identity and scheduler, no real agent",
                runs=[drill(x) for x in ("team", "fleet")],
            ),
            indent=2,
        )
    )
