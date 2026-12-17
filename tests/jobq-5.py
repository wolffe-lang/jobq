def ok(p):
    assert p.returncode == 0, p
    return p.stdout


def launch_failure(cli, root, denied):
    q = root / "q"
    ok(cli("init", q))
    exe = root / "command"
    if denied:
        exe.write_text("#!/bin/sh\nexit 0\n")
        exe.chmod(0o600)
    ok(cli("add", "--dir", q, "--", exe))
    p = cli("run", "--dir", q)
    code = 126 if denied else 127
    record = (q / "failed" / "000001-1.job").read_text()
    assert f"exit={code}\n" in record and "status=failed\n" in record, record
    assert p.returncode == 1, p


def missing(cli, root, _env, _binary):
    launch_failure(cli, root, False)


def denied(cli, root, _env, _binary):
    launch_failure(cli, root, True)


def before_spawn(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    (q / "log" / "1.log").mkdir()
    marker = root / "spawned"
    ok(cli("add", "--dir", q, "--", "/usr/bin/touch", marker))
    p = cli("run", "--dir", q)
    assert not marker.exists()
    assert p.returncode == 2 and b"log/1.log" in p.stderr, p
    pending = q / ("queue-v2" if (q / "queue-v2").is_dir() else "queue")
    assert list(pending.glob("*.job")) or list((q / "running").glob("*.job"))


def after_spawn(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    dest = q / "done" / "000001-1.job"
    ok(cli("add", "--dir", q, "--", "/bin/mkdir", dest))
    p = cli("run", "--dir", q)
    assert dest.is_dir() and (q / "running" / dest.name).is_file()
    assert p.returncode == 2 and b"done/000001-1.job" in p.stderr, p


def unchanged(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    ok(cli("add", "--dir", q, "--", "/bin/true"))
    ok(cli("run", "--dir", q))
    ok(cli("add", "--dir", q, "--", "/bin/sh", "-c", "exit 3"))
    p = cli("run", "--dir", q)
    assert p.returncode == 1, p
    assert "exit=3\n" in (q / "failed" / "000002-2.job").read_text()


CASES = {"run-missing-command": missing, "run-denied-command": denied,
         "run-log-error": before_spawn, "run-finish-error": after_spawn,
         "run-healthy-and-command-error": unchanged}
