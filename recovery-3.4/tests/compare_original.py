"""Optional offline check against the reviewed, hash-pinned sanitized attachment."""

import ast, hashlib, json, sys, zipfile
from pathlib import Path
from measure import wakes
from test_hooks import message

p = Path(sys.argv[1])
if (
    hashlib.sha256(p.read_bytes()).hexdigest()
    != "ed523806f9172aa3ab6982736fb4f1709d7ca103d9ae493a6a5ce9997b635562"
):
    raise SystemExit("Different input. Review its code separately.")
with zipfile.ZipFile(p) as z:
    code = ast.parse(z.read("hooks/poll_wake.py"))
fn = next(n for n in code.body if isinstance(n, ast.FunctionDef) and n.name == "decide")
scope = {"__builtins__": {}}
exec(compile(ast.Module([fn], type_ignores=[]), "<reviewed-decide>", "exec"), scope)
last = None
before = 0
for t in range(0, 3600, 15):
    active, _ = scope["decide"](message(1), last, t, 60)
    if active:
        before += 1
        last = t
assert before == 240
print(
    json.dumps(
        dict(
            original=before,
            default=len(wakes(False)),
            optional=len(wakes(True)),
            scenario="same urgent, no ACK for 3600 seconds",
        )
    )
)
