import os
from pathlib import Path
import re
import subprocess
import time


NAME = "000001-1.job"


def ok(p):
    assert p.returncode == 0, p
    return p.stdout


def add(cli, root, *cmd):
    q = root / "q"
    ok(cli("init", q))
    assert ok(cli("add", "--dir", q, "--", *cmd)).strip() == b"1"
    return q


def echo_record(cli, root):
    return add(cli, root, "/bin/echo", "recovered")


def assert_recovered(cli, q):
    ok(cli("run", "--dir", q, "--once"))
    assert not (q / "running" / NAME).exists()
    assert (q / "done" / NAME).is_file()
    assert (q / "log" / "1.log").read_bytes() == b"recovered\n"


def unleased(cli, root, _env, _binary):
    q = echo_record(cli, root)
    (q / "queue-v2" / NAME).rename(q / "running" / NAME)
    assert_recovered(cli, q)


def carried_pending(cli, root, _env, _binary):
    q = echo_record(cli, root)
    rec = q / "queue-v2" / NAME
    with rec.open("a") as stream:
        stream.write("runner=interrupted\nlease=1\nstarted=1\n")
    assert_recovered(cli, q)


def retry_marker(cli, root, _env, _binary):
    q = echo_record(cli, root)
    source = q / "queue-v2" / NAME
    claimed = q / "running" / NAME
    source.rename(claimed)
    s = claimed.read_text().replace("tries=0\n", "tries=1\n") + "status=retry-pending\n"
    claimed.write_text(s)
    assert_recovered(cli, q)
    assert "tries=1\n" in (q / "done" / NAME).read_text()


def claim_kill(cli, root, env, binary):
    side_effect = root / "effects"
    q = add(cli, root, "/bin/sh", "-c", 'printf x >> "$1"', "sh", side_effect)
    before, after = q / "queue-v2" / NAME, q / "running" / NAME
    marker = root / "rename-observed"
    barrier = Path(env["JOBQ_CLAIM_BARRIER"])
    child_env = {**env, "LD_PRELOAD": str(barrier), "JOBQ_BARRIER_FROM": str(before),
                 "JOBQ_BARRIER_TO": str(after), "JOBQ_BARRIER_MARKER": str(marker)}
    child = subprocess.Popen([binary, "run", "--dir", q, "--lease", "1", "--once"],
                             cwd=root, env=child_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 8
        # The child creates the marker only after the actual rename returned success.
        while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert marker.exists(), "runner never reached the claim rename barrier"
        assert after.is_file() and not before.exists() and not side_effect.exists()
        fields = dict(line.split("=", 1) for line in after.read_text().splitlines())
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=10)
    assert child.returncode == -9, (child.pid, child.returncode)
    lease = int(fields.get("lease", "0"))
    while time.time_ns() // 1_000_000 <= lease:
        assert time.monotonic() < deadline, lease
        time.sleep(0.01)
    ok(cli("run", "--dir", q, "--once"))
    assert not after.exists(), "record stranded after the runner was killed at the claim rename"
    assert (q / "done" / NAME).is_file() and side_effect.read_bytes() == b"x"


def terminal_replay(cli, root, code):
    side_effect = root / "effects"
    terminal = "done" if code == 0 else "failed"
    state = root / "q" / terminal / NAME
    cmd = 'if [ ! -e "$1" ]; then mkdir "$2"; fi; printf x >> "$1"; exit "$3"'
    q = add(cli, root, "/bin/sh", "-c", cmd, "sh", side_effect, state, str(code))
    first = cli("run", "--dir", q, "--lease", "1")
    assert first.returncode == 2 and str(state).encode() in first.stderr, first
    assert state.is_dir() and side_effect.read_bytes() == b"x"
    record = q / "running" / NAME
    original = record.read_text()
    assert f"exit={code}\n" in original
    assert f"status={'ok' if code == 0 else 'failed'}\n" in original
    # Remove the fault and advance the persisted lease to an expired state.
    state.rmdir()
    expired, n = re.subn(r"(?m)^lease=\d+$", "lease=1", original)
    assert n == 1, original
    record.write_text(expired)
    second = cli("run", "--dir", q)
    assert side_effect.read_bytes() == b"x", "lease recovery executed a terminal record a second time"
    assert second.returncode == 0 and state.read_text() == expired and not record.exists(), second


def terminal_success(cli, root, _env, _binary):
    terminal_replay(cli, root, 0)


def terminal_failure(cli, root, _env, _binary):
    terminal_replay(cli, root, 9)


def partial(cli, root, _env, _binary):
    q = echo_record(cli, root)
    path = q / "running" / NAME
    (q / "queue-v2" / NAME).rename(path)
    path.write_bytes(b'id=1\ncmd=["/bin/echo"')
    p = cli("run", "--dir", q)
    assert p.returncode == 2 and str(path).encode() in p.stderr, p
    assert path.exists() and not (q / "log" / "1.log").exists()


CASES = {"claim-missing-lease": unleased, "claim-kill-after-rename": claim_kill,
         "terminal-success-not-replayed": terminal_success, "terminal-failure-not-replayed": terminal_failure,
         "running-partial-refused": partial, "recovery-retry-intent": retry_marker,
         "pending-stamp-still-runs": carried_pending}
