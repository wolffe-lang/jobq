"""Run a CLI regression file against an already-built binary."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile


def run_cases(suite, binary, scratch):
    binary, scratch = Path(binary).resolve(), Path(scratch).resolve()
    cases = runpy.run_path(suite)["CASES"]
    if not cases:
        raise ValueError("expected at least one named case")
    bad = 0
    for name, case in cases.items():
        with tempfile.TemporaryDirectory(prefix=f"{name}-", dir=scratch) as path:
            root = Path(path)
            home = root / "home"
            home.mkdir()
            env = {**os.environ, "HOME": str(home), "SHELL": "/bin/sh", "TMPDIR": path}

            def cli(*args, data=None):
                return subprocess.run([binary, *args], input=data,
                                      stdin=subprocess.DEVNULL if data is None else None,
                                      capture_output=True, timeout=30, cwd=root, env=env)

            try:
                case(cli, root, env, binary)
            except Exception as exc:
                print(f"FAIL {name}: {type(exc).__name__}: {exc}", flush=True)
                bad += 1
            else:
                print(f"PASS {name}", flush=True)
    print(f"CASES {len(cases)}", flush=True)
    return int(bad != 0)


if __name__ == "__main__":
    sys.exit(run_cases(*sys.argv[1:]))
