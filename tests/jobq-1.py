import os
from pathlib import Path
import selectors
import subprocess


def isolation(_cli, root, env, binary):
    source = Path(__file__).resolve().parent.parent
    shell = source / "test.sh"
    unit = source / "main_test.lu"
    # Refuse to run a known unsafe cleanup even in a test environment.
    assert "/tmp/jobq-test-" not in shell.read_text(), "acceptance harness has a shared cleanup prefix"
    assert "/tmp/jobq-test-" not in unit.read_text(), "unit fixtures ignore configured scratch"
    sentinel = root / "jobq-test-unowned"
    sentinel.mkdir()
    (sentinel / "keep").touch()
    env = {**env, "JOBQ_TEST_BINARY": str(binary)}
    procs = [subprocess.Popen(["bash", shell, "--fixture-only"], cwd=root, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) for _ in range(2)]
    try:
        paths = []
        with selectors.DefaultSelector() as ready:
            for proc in procs:
                ready.register(proc.stdout, selectors.EVENT_READ)
            while len(paths) != len(procs):
                events = ready.select(timeout=10)
                assert events, "timed out waiting for private fixture roots"
                for key, _ in events:
                    ready.unregister(key.fileobj)
                    line = key.fileobj.readline().rstrip(b"\n")
                    assert line.startswith(b"fixture-root="), line
                    paths.append(Path(os.fsdecode(line.removeprefix(b"fixture-root="))))
        assert len(set(paths)) == 2 and all(p.parent == root and p.is_dir() for p in paths), paths
    finally:
        statuses = [proc.communicate(b"\n", timeout=30) for proc in procs]
    assert [proc.returncode for proc in procs] == [0, 0], statuses
    assert sorted(p.name for p in root.iterdir()) == ["home", sentinel.name]
    assert (sentinel / "keep").is_file()


CASES = {"fixtures-parallel": isolation}
