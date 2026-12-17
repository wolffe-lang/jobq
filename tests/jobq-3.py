import concurrent.futures
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import threading


def ok(p):
    assert p.returncode == 0, p
    return p.stdout


def pending(q):
    # The old layout is used by the red control; the versioned one refuses old adders.
    return q / ("queue-v2" if (q / "queue-v2").is_dir() else "queue")


def race(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    tokens = [f"token-{n:02d}" for n in range(24)]
    barrier = threading.Barrier(len(tokens), timeout=15)

    def enqueue(token):
        barrier.wait()
        result = cli("add", "--dir", q, "--", "/bin/echo", token)
        return int(ok(result)), token

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(tokens)) as pool:
        receipts = list(pool.map(enqueue, tokens))
    assert len({number for number, _ in receipts}) == len(tokens), receipts
    for number, token in receipts:
        fields = dict(line.split("=", 1) for line in (
            pending(q) / f"{number:06d}-{number}.job").read_text().splitlines())
        assert fields["id"] == str(number), fields
        assert json.loads(fields["cmd"]) == ["/bin/echo", token], fields
    ok(cli("run", "--dir", q, "-j", "4"))
    logs = sorted(p.read_text().strip() for p in (q / "log").glob("*.log"))
    assert logs == tokens, logs


def crash_state(cli, root, point):
    q = root / "q"
    ok(cli("init", q))
    args = ("add", "--dir", q, "--", "/bin/echo")
    assert ok(cli(*args, "first")).strip() == b"1"
    high = q / ".add.high-water"
    stage = q / ".add.record.tmp"
    job = pending(q) / "000002-2.job"
    if point == "unsynced":
        (q / ".add.high-water.tmp").write_text("2\n")
    else:
        high.write_text("2\n")
        stage.write_text('id=2\ncmd=["/bin/echo", "interrupted"]\nadded=1\ntries=0\n')
        if point == "linked":
            os.link(stage, job)
    receipt = ok(cli(*args, "later")).strip()
    expected = b"2" if point == "unsynced" else b"3"
    assert receipt == expected, (receipt, expected)
    assert not stage.exists() and not (q / ".add.high-water.tmp").exists(), stage
    ok(cli("run", "--dir", q))
    expected_tokens = ["first", "interrupted", "later"] if point == "linked" else ["first", "later"]
    assert sorted(p.read_text().strip() for p in (q / "log").glob("*.log")) == expected_tokens


def before_sync(cli, root, _env, _binary):
    crash_state(cli, root, "unsynced")


def before_link(cli, root, _env, _binary):
    crash_state(cli, root, "staged")


def before_receipt(cli, root, _env, _binary):
    crash_state(cli, root, "linked")


def refused_batch(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    active = pending(q)
    active.rmdir()
    active.write_text("not a directory")
    batch = root / "batch"
    batch.write_text("/bin/echo a\n")
    p = cli("add", "--dir", q, "-f", batch)
    assert p.returncode == 2 and b"added" not in p.stdout, p
    direct = cli("add", "--dir", q, "--", "/bin/echo", "a")
    assert direct.returncode == 2 and not direct.stdout.strip().isdigit(), direct


def mixed(cli, root, env, _binary):
    q = root / "q"
    ok(cli("init", q))
    old = Path(env["JOBQ_OLD_BINARY"])
    args = ("add", "--dir", q, "--", "/bin/echo")
    proc = subprocess.Popen([old, *args, "old-token"], cwd=root, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        new = cli(*args, "new-token")
    finally:
        out, err = proc.communicate(timeout=30)
    assert proc.returncode != 0 and not out.strip().isdigit(), (proc.returncode, out, err)
    assert ok(new).strip() == b"1", new
    ok(cli("run", "--dir", q))
    assert [p.read_text().strip() for p in (q / "log").glob("*.log")] == ["new-token"]


def running_legacy(cli, root, env, _binary):
    q = root / "q"
    old = Path(env["JOBQ_OLD_BINARY"])
    subprocess.run([old, "init", q], cwd=root, env=env, check=True, capture_output=True, timeout=30)
    entry = q / "running" / "000001-1.job"
    entry.write_text('id=1\ncmd=["/bin/echo", "old"]\ntries=0\n')
    p = cli("add", "--dir", q, "--", "/bin/echo", "new")
    assert p.returncode == 2 and b"jobq migrate" in p.stderr, p
    dest = root / "dest"
    migration = cli("migrate", q, dest)
    assert migration.returncode == 2 and b"running" in migration.stderr.lower(), migration
    assert not dest.exists()
    assert entry.exists() and not list((q / "queue").iterdir())


def private(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    ok(cli("add", "--dir", q, "--", "/bin/echo", "private"))
    assert stat.S_IMODE(q.stat().st_mode) == 0o700, q
    assert not (q / "queue").exists()
    for path in (q / ".add.lock", q / ".add.high-water",
                 next(pending(q).glob("*.job"))):
        assert path.is_file() and stat.S_IMODE(path.stat().st_mode) == 0o600, path



def old_refusal(_cli, root, env, _binary):
    old = Path(env["JOBQ_OLD_BINARY"])
    q = root / "former"
    direct = subprocess.run([old, "add", "--dir", q, "--", "/bin/echo", "old"], cwd=root,
                            env=env, capture_output=True, timeout=30)
    assert direct.returncode == 2 and direct.stdout == b"jobq: cannot create job\n", direct
    batch = root / "batch"
    batch.write_text("/bin/echo old\n")
    result = subprocess.run([old, "add", "--dir", q, "-f", batch], cwd=root,
                            env=env, capture_output=True, timeout=30)
    assert result.returncode == 0 and result.stdout == b"jobq: added 0 jobs\n", result
    assert not q.exists()


def legacy(root, env):
    q = root / "q"
    old = Path(env["JOBQ_OLD_BINARY"])
    for args in [("init", q), *(("add", "--dir", q, "--", "/bin/echo", token)
                                  for token in ("old-first", "old-second"))]:
        subprocess.run([old, *args], cwd=root, env=env, capture_output=True, check=True, timeout=30)
    prior = {p.name: p.read_bytes() for p in (q / "queue").glob("*.job")}
    assert sorted(prior) == ["000001-1.job", "000002-2.job"], prior
    return q, prior


def migrate_at(cli, root, env, cut):
    q, prior = legacy(root, env)
    dest = root / "dest"
    if cut >= 1:
        (q / ".add.migration").write_text(f"{q}\n{dest}\n")
    if cut >= 2:
        q.rename(dest)
    if cut >= 3:
        (dest / "queue").rename(dest / "queue-v2")
    if cut == 0:
        p = cli("add", "--dir", q, "--", "/bin/echo", "blocked")
        assert p.returncode == 2 and b"jobq migrate" in p.stderr, p
    for _ in range(2):
        report = ok(cli("migrate", q, dest))
        assert b"added 0 jobs" in report and b"exit 0" in report, report
        assert not q.exists() and not (dest / "queue").exists()
        assert {p.name: p.read_bytes() for p in pending(dest).glob("*.job")} == prior
    assert ok(cli("add", "--dir", dest, "--", "/bin/echo", "new-third")).strip() == b"3"
    ok(cli("run", "--dir", dest))
    logs = sorted(p.read_text().strip() for p in (dest / "log").glob("*.log"))
    assert logs == ["new-third", "old-first", "old-second"], logs


def refuse_migration(cli, q, dest, prior, reason):
    p = cli("migrate", q, dest)
    assert p.returncode == 2 and reason in p.stderr.lower(), p
    assert not (q / ".add.migration").exists()
    assert not (q / "queue-v2").exists()
    assert {p.name: p.read_bytes() for p in (q / "queue").glob("*.job")} == prior


def destination_exists(cli, root, env, _binary):
    q, prior = legacy(root, env)
    dest = root / "dest"
    dest.mkdir()
    ino = dest.stat().st_ino
    refuse_migration(cli, q, dest, prior, b"exists")
    assert dest.stat().st_ino == ino and not list(dest.iterdir())


def cross_device(cli, root, env, _binary):
    q, prior = legacy(root, env)
    shm = Path("/dev/shm")
    assert shm.is_dir() and q.stat().st_dev != shm.stat().st_dev, "need a separate container tmpfs"
    with tempfile.TemporaryDirectory(prefix="jobq-migration-", dir=shm) as tmp:
        dest = Path(tmp) / "dest"
        refuse_migration(cli, q, dest, prior, b"filesystem")
        assert not dest.exists()


def migrating(cut):
    def case(cli, root, env, _binary):
        migrate_at(cli, root, env, cut)
    return case


CASES = {"add-race": race, "add-crash-before-sync": before_sync,
         "add-crash-before-link": before_link, "add-crash-before-receipt": before_receipt,
         "add-refused-batch": refused_batch, "add-mixed-versions": mixed,
         "add-legacy-running": running_legacy, "add-private-record": private,
         "add-old-refused-at-missing-root": old_refusal,
         "migrate-legacy": migrating(0), "migrate-after-intent": migrating(1),
         "migrate-after-root-move": migrating(2), "migrate-after-pending-move": migrating(3),
         "migrate-existing-destination": destination_exists, "migrate-cross-filesystem": cross_device}
