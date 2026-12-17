import json
import sys


def ok(p):
    assert p.returncode == 0, p
    return p.stdout


def roundtrip(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    payload = ['a"b', r"path\part", "mé🐺", "", "\t\n\r\b\f\x01\x1f", "tail"]
    probe = "import json,sys; print(json.dumps(sys.argv[1:]))"
    ok(cli("add", "--dir", q, "--", sys.executable, "-I", "-c", probe, *payload))
    pending = q / ("queue-v2" if (q / "queue-v2").is_dir() else "queue")
    record = next(pending.glob("*.job")).read_bytes().split(b"\n")
    cmd = json.loads(next(line[4:] for line in record if line.startswith(b"cmd=")))
    assert cmd[-len(payload):] == payload, cmd
    ok(cli("run", "--dir", q))
    assert json.loads((q / "log" / "1.log").read_text()) == payload


def options(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    payload = ["--help", "--dir", "not-the-queue", "-f", "a", "--"]
    probe = "import json,sys; print(json.dumps(sys.argv[1:]))"
    p = cli("add", "--dir", q, "--", sys.executable, "-I", "-c", probe, *payload)
    assert ok(p) == b"1\n", p
    ok(cli("run", "--dir", q))
    assert json.loads((q / "log" / "1.log").read_text()) == payload


def invalid_argv(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    p = cli("add", "--dir", q, "--", "/bin/echo", b"\xff")
    assert p.returncode == 2 and b"UTF-8" in p.stderr, p
    pending = q / ("queue-v2" if (q / "queue-v2").is_dir() else "queue")
    assert not list(pending.iterdir())


def malformed(cli, root, _env, _binary):
    q = root / "q"
    ok(cli("init", q))
    pending = q / ("queue-v2" if (q / "queue-v2").is_dir() else "queue")
    for i, content in enumerate((r'["/bin/echo", "a",]', r'["/bin/echo" "a"]',
                                 r'["/bin/echo", "\q"]', r'["/bin/echo", "\u0000"]',
                                 r'["/bin/echo", 1]'), 1):
        (pending / f"{i:06d}-{i}.job").write_text(f"id={i}\ncmd={content}\n")
    cli("run", "--dir", q)
    assert len(list(pending.glob("*.job"))) == 5
    assert not list((q / "log").iterdir())


CASES = {"argv-roundtrip": roundtrip, "argv-options": options,
         "argv-invalid-utf8": invalid_argv, "argv-malformed": malformed}
