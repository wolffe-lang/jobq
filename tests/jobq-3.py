import concurrent.futures
import json
import os
from pathlib import Path
import stat
import subprocess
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
    assert p.returncode == 2 and b"running" in p.stderr.lower(), p
    migration = cli("migrate", q)
    assert migration.returncode == 2 and b"running" in migration.stderr.lower(), migration
    assert entry.exists() and not list((q / "queue").iterdir())


def private(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    ok(cli("add", "--dir", q, "--", "/bin/echo", "private"))
    assert stat.S_IMODE(q.stat().st_mode) == 0o700, q
    for path in (q / ".add.lock", q / ".add.high-water", q / "queue",
                 next(pending(q).glob("*.job"))):
        assert path.is_file() and stat.S_IMODE(path.stat().st_mode) == 0o600, path



def old_marker(_cli, root, env, _binary):
    q = root / "q"
    q.mkdir()
    (q / "queue").write_text("jobq queue v2\n")
    old = Path(env["JOBQ_OLD_BINARY"])
    result = subprocess.run([old, "add", "--dir", q, "--", "/bin/echo", "old"], cwd=root,
                            env=env, capture_output=True, timeout=30)
    assert result.returncode != 0 and not result.stdout.strip().isdigit(), result


def migrate_at(cli, root, env, cut):
    q = root / "q"
    old = Path(env["JOBQ_OLD_BINARY"])
    for args in [("init", q), *(("add", "--dir", q, "--", "/bin/echo", token)
                                  for token in ("old-first", "old-second"))]:
        subprocess.run([old, *args], cwd=root, env=env, capture_output=True, check=True, timeout=30)
    prior = {p.name: p.read_bytes() for p in (q / "queue").glob("*.job")}
    assert sorted(prior) == ["000001-1.job", "000002-2.job"], prior
    if cut >= 1:
        (q / "queue").rename(q / "queue-v2")
    if cut == 2:
        (q / ".add.migration.tmp").write_text("jobq queue v2\n")
    if cut == 3:
        (q / "queue").write_text("jobq queue v2\n")
    if cut < 3:
        p = cli("add", "--dir", q, "--", "/bin/echo", "blocked")
        assert p.returncode == 2 and b"jobq migrate" in p.stderr, p
    for _ in range(2):
        ok(cli("migrate", q))
        assert (q / "queue").is_file()
        assert {p.name: p.read_bytes() for p in pending(q).glob("*.job")} == prior
    assert ok(cli("add", "--dir", q, "--", "/bin/echo", "new-third")).strip() == b"3"
    ok(cli("run", "--dir", q))
    logs = sorted(p.read_text().strip() for p in (q / "log").glob("*.log"))
    assert logs == ["new-third", "old-first", "old-second"], logs


def migrating(cut):
    def case(cli, root, env, _binary):
        migrate_at(cli, root, env, cut)
    return case


CASES = {"add-race": race, "add-crash-before-sync": before_sync,
         "add-crash-before-link": before_link, "add-crash-before-receipt": before_receipt,
         "add-refused-batch": refused_batch, "add-mixed-versions": mixed,
         "add-legacy-running": running_legacy, "add-private-record": private,
         "add-old-refused-by-marker": old_marker,
         "migrate-legacy": migrating(0), "migrate-after-rename": migrating(1),
         "migrate-after-marker-stage": migrating(2), "migrate-after-marker": migrating(3)}
