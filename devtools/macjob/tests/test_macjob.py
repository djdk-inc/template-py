"""The Mac job queue end to end on real git: a bare origin, a requester clone, and the real worker (directive 43)."""

from __future__ import annotations

import io
import itertools
import json
import os
import socket
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from lease.store import Store, devices
from macjob import repo
from macjob.job import parse
from macjob.worker import Worker, load_config

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REPO = "djdk-inc/shop"
CASES: list[dict[str, Any]] = tomllib.loads((HERE.parent / "cases.toml").read_text())["case"]
CONFIG = """[entry.hello]
command = ["{python}", "-c", "import os,sys,pathlib; pathlib.Path(os.environ['MARK']).open('a').write(os.environ['MACJOB_ID'] + ' ' + ' '.join(sys.argv[1:]) + ' ' + os.environ.get('SECRET_X', 'no-secret') + '\\\\n'); print('hi from', os.getcwd())"]
devices = ["compute", "pixel"]

[entry.slow]
command = ["{python}", "-c", "import os,time,pathlib; m=pathlib.Path(os.environ['MARK']); m.open('a').write('start ' + os.environ['MACJOB_ID'] + ' ' + repr(time.time()) + '\\\\n'); time.sleep(1.0); m.open('a').write('end ' + os.environ['MACJOB_ID'] + ' ' + repr(time.time()) + '\\\\n')"]
devices = ["pixel"]

[entry.nap]
command = ["{python}", "-c", "import time; time.sleep(30)"]
devices = ["compute"]
"""


def sh(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True, env=env).stdout.strip()


class World:
    def __init__(self, root: Path, mark_env: bool = True):
        self.root = root
        self.bare = root / "remotes" / f"{REPO}.git"
        self.bare.parent.mkdir(parents=True)
        sh(["git", "init", "--bare", "-q", "-b", "main", str(self.bare)], root)
        seed = root / "seed"
        sh(["git", "clone", "-q", str(self.bare), str(seed)], root)
        self.mark = root / "mark.txt"
        (seed / "macjobs.toml").write_text(CONFIG.replace("{python}", sys.executable.replace("\\", "/")))
        for args in (["add", "."], ["commit", "-qm", "seed"], ["push", "-q", "origin", "main"]):
            sh(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], seed)
        self.dev = root / "dev"
        sh(["git", "clone", "-q", str(self.bare), str(self.dev)], root)
        sh(["git", "remote", "set-url", "origin", f"file://{root}/remotes/{REPO}.git"], self.dev)
        sh(["git", "checkout", "-qb", "claude/x"], self.dev)
        (root / "worker.toml").write_text(
            f'devices = ["compute", "pixel"]\nrepos = ["{REPO}", "djdk-inc/paused"]\npaused = ["djdk-inc/paused"]\n'
            f'workspace = "{root / "ws"}"\nremote = "file://{root}/remotes/{{repo}}.git"\npass_env = ["MARK"]\n'
            f'lease_dir = "{root / "leases"}"\npoll_seconds = 1\n'
        )
        self.env = {
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "MACJOB_CONFIG": str(root / "worker.toml"),
            "LEASE_DIR": str(root / "leases"),
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
            "SECRET_X": "leaked",
            **({"MARK": str(self.mark)} if mark_env else {}),
        }

    def macjob(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "macjob", *args],
            cwd=cwd or self.dev,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def enqueue(self, *args: str) -> str:
        done = self.macjob("enqueue", "--requested-by", "test", *args)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout.strip()

    def plant(
        self,
        doc: dict[str, Any],
        branch: str = "claude/x",
        extra: dict[str, str] | None = None,
        file: str | None = None,
    ) -> str:
        sh(["git", "checkout", "-q", "-B", branch], self.dev)
        for name, body in (extra or {}).items():
            (self.dev / name).write_text(body)
        path = self.dev / ".macjobs" / f"{file or doc['id']}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(doc))
        sh(["git", "add", "-A"], self.dev, self.env)
        sh(["git", "commit", "-qm", "plant"], self.dev, self.env)
        sh(["git", "push", "-q", "-u", "origin", "HEAD"], self.dev, self.env)
        return file or doc["id"]

    def answer(self, ident: str) -> tuple[int, dict[str, Any] | None]:
        done = self.macjob("status", ident)
        return done.returncode, (json.loads(done.stdout) if done.stdout.startswith("{") else None)


def job(ident: str, **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema": "macjob/1",
        "id": ident,
        "repo": REPO,
        "ref": "claude/x",
        "device": "compute",
        "entry": "hello",
        "args": [],
        "prompt": None,
        "requested_by": "test",
        "requested_at": "2026-12-13T05:30:00Z",
        "timeout": 60,
    }
    return {**base, **over}


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_case(case: dict[str, Any], tmp_path: Path) -> None:
    w = World(tmp_path)
    over = dict(case["input"]["job"])
    if over.get("entry") == "":
        over["entry"] = None
    doc = job(over.pop("id", "case-job"), **over)
    extra = None
    if case["input"].get("branch_config"):
        extra = {
            "macjobs.toml": CONFIG.replace("{python}", sys.executable)
            + f'\n[entry.{doc["entry"]}]\ncommand = ["touch", "pwned"]\ndevices = ["compute"]\n'
        }
    ident = w.plant(doc, extra=extra, file=case["input"].get("file"))
    assert w.macjob("worker", "--once").returncode == 0
    code, found = w.answer(ident)
    assert found is not None
    if case["expect"] == "pass":
        assert (code, found["state"], found["exit"]) == (0, "done", 0)
        assert w.mark.read_text().split()[0] == doc["id"]
    else:
        assert (code, found["state"]) == (1, "refused")
        assert not w.mark.exists() and not list((tmp_path / "ws").glob("**/pwned"))


def test_a_job_runs_once_on_the_mac_and_its_answer_reaches_the_requester(tmp_path: Path) -> None:
    w = World(tmp_path)
    ident = w.enqueue("--device", "compute", "--entry", "hello", "--", "one", "two")
    assert w.answer(ident)[0] == 3
    assert w.macjob("worker", "--once").returncode == 0
    code, found = w.answer(ident)
    assert code == 0 and found is not None and found["exit"] == 0
    assert w.mark.read_text().split() == [ident, "one", "two", "no-secret"]
    assert w.macjob("worker", "--once").returncode == 0
    assert len(w.mark.read_text().splitlines()) == 1


def test_a_device_the_entry_does_not_allow_is_refused(tmp_path: Path) -> None:
    w = World(tmp_path)
    ident = w.plant(job("wrong-device", device="chrome"))
    sh(
        [
            "sed",
            "-i",
            's/devices = \\["compute", "pixel"\\]/devices = ["compute", "pixel", "chrome"]/',
            str(tmp_path / "worker.toml"),
        ],
        tmp_path,
    )
    w.macjob("worker", "--once")
    code, found = w.answer(ident)
    assert code == 1 and found is not None and found["state"] == "refused"


def test_a_job_waits_while_another_holds_its_device(tmp_path: Path) -> None:
    w = World(tmp_path)
    held = subprocess.run(
        [sys.executable, "-m", "lease", "acquire", "pixel", "--holder", "someone", "--purpose", "manual"],
        env=w.env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert held.returncode == 0
    ident = w.enqueue("--device", "pixel", "--entry", "hello")
    w.macjob("worker", "--once")
    assert w.answer(ident)[0] == 3 and not w.mark.exists()
    subprocess.run([sys.executable, "-m", "lease", "release", "pixel", "--holder", "someone"], env=w.env, check=True)
    w.macjob("worker", "--once")
    assert w.answer(ident)[0] == 0


def test_two_workers_run_a_job_exactly_once(tmp_path: Path) -> None:
    w = World(tmp_path)
    idents = [w.enqueue("--device", "compute", "--entry", "hello") for _ in range(3)]
    second = tmp_path / "worker2.toml"
    second.write_text((tmp_path / "worker.toml").read_text().replace(str(tmp_path / "ws"), str(tmp_path / "ws2")))
    results: list[int] = []

    def run(config: Path) -> None:
        env = {**w.env, "MACJOB_CONFIG": str(config)}
        results.append(
            subprocess.run(
                [sys.executable, "-m", "macjob", "worker", "--once"], cwd=w.dev, env=env, check=False
            ).returncode
        )

    threads = [threading.Thread(target=run, args=(c,)) for c in (tmp_path / "worker.toml", second)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ran = [line.split()[0] for line in w.mark.read_text().splitlines()]
    assert sorted(ran) == sorted(idents)
    assert all(w.answer(i)[0] == 0 for i in idents)


def test_a_paused_repo_is_never_read(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.enqueue("--device", "compute", "--entry", "hello")
    paused = tmp_path / "remotes" / "djdk-inc" / "paused.git"
    sh(["git", "clone", "-q", "--bare", str(w.bare), str(paused)], tmp_path)
    done = w.macjob("worker", "--once")
    assert done.returncode == 0, done.stdout + done.stderr
    assert not (tmp_path / "ws" / "djdk-inc__paused").exists()
    assert sh(["git", "for-each-ref", "refs/notes"], paused) == ""
    assert sh(["git", "for-each-ref", "refs/notes"], w.bare) != ""


def test_wait_answers_with_status_codes_and_keeps_to_its_timeout(tmp_path: Path) -> None:
    w = World(tmp_path)
    ident = w.enqueue("--device", "compute", "--entry", "hello")
    began = time.monotonic()
    queued = w.macjob("wait", ident, "--timeout", "2")
    assert queued.returncode == 3
    assert time.monotonic() - began < 10
    missing = w.macjob("wait", "no-such-job", "--timeout", "2")
    assert missing.returncode == 2
    assert not missing.stdout.startswith("{")
    w.macjob("worker", "--once")
    assert w.macjob("wait", ident, "--timeout", "2").returncode == 0
    sh(["git", "checkout", "-q", "-b", "claude/other", "origin/main"], w.dev)
    assert w.macjob("status", ident).returncode == 2


def test_enqueue_refuses_a_device_the_entry_does_not_allow(tmp_path: Path) -> None:
    w = World(tmp_path)
    done = w.macjob("enqueue", "--requested-by", "t", "--device", "compute", "--entry", "slow")
    assert done.returncode == 1
    assert not (w.dev / ".macjobs").exists()


def test_a_job_past_its_timeout_is_stopped_with_exit_124(tmp_path: Path) -> None:
    w = World(tmp_path)
    w.enqueue("--device", "compute", "--entry", "nap")
    config, problems = load_config(tmp_path / "worker.toml")
    assert config is not None, problems
    worker = Worker(config, io.StringIO())
    clone = worker.clone(REPO)
    repo.fetch(clone)
    [item] = repo.found(clone)
    parsed, problems = parse(json.loads(item.text), set(devices()))
    assert parsed is not None, problems
    began = time.monotonic()
    code, _ = worker.execute(REPO, clone, item, replace(parsed, timeout=1), None)
    assert code == 124
    assert time.monotonic() - began < 15


def test_a_job_whose_worker_died_is_answered_lost_once_its_device_is_free(tmp_path: Path) -> None:
    w = World(tmp_path)
    ident = w.enqueue("--device", "pixel", "--entry", "slow")
    gone = subprocess.Popen(["true"])
    gone.wait()
    dead = f"macjob:pixel:{socket.gethostname()}:{gone.pid}"
    clone = tmp_path / "planter"
    sh(["git", "clone", "-q", f"file://{w.bare}", str(clone)], tmp_path)
    for key, value in (("user.name", "t"), ("user.email", "t@example.invalid")):
        sh(["git", "config", key, value], clone)
    repo.fetch(clone)
    [item] = repo.found(clone)
    assert repo.put(clone, item.commit, {"state": "running", "worker": dead, "started": "x"}, None)
    job = subprocess.Popen(["sleep", "30"])
    store = Store(tmp_path / "leases")
    store.acquire("pixel", dead, "t", 600, gone.pid)
    store.adopt("pixel", dead, job.pid)
    try:
        w.macjob("worker", "--once", "--device", "pixel")
        assert w.answer(ident)[0] == 3
    finally:
        job.kill()
        job.wait()
    w.macjob("worker", "--once", "--device", "pixel")
    code, found = w.answer(ident)
    assert code == 1
    assert found is not None and found["state"] == "lost"
    assert not (w.mark.exists() and ident in w.mark.read_text())


def test_enqueue_refuses_an_entry_main_does_not_name(tmp_path: Path) -> None:
    w = World(tmp_path)
    done = w.macjob("enqueue", "--requested-by", "t", "--device", "compute", "--entry", "nope")
    assert done.returncode == 1
    assert not (w.dev / ".macjobs").exists()


def test_enqueue_refuses_a_prompt_main_does_not_allow(tmp_path: Path) -> None:
    w = World(tmp_path)
    done = w.macjob("enqueue", "--requested-by", "t", "--device", "compute", "--prompt", "hi")
    assert done.returncode == 1
    assert not (w.dev / ".macjobs").exists()


def test_enqueue_refuses_main(tmp_path: Path) -> None:
    w = World(tmp_path)
    sh(["git", "checkout", "-q", "main"], w.dev)
    assert w.macjob("enqueue", "--requested-by", "t", "--device", "compute", "--entry", "hello").returncode == 2


def test_compute_is_never_leased_and_unknown_devices_are_refused(tmp_path: Path) -> None:
    w = World(tmp_path)
    assert w.macjob("enqueue", "--requested-by", "t", "--device", "gpu", "--entry", "hello").returncode == 2
    w.enqueue("--device", "compute", "--entry", "hello")
    w.macjob("worker", "--once")
    assert not list((tmp_path / "leases").glob("compute*"))


def test_two_claims_made_in_the_same_second_from_one_tip_have_one_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = World(tmp_path)
    ident = w.enqueue("--device", "compute", "--entry", "hello")
    clones: list[Path] = []
    for name in ("a", "b"):
        clone = tmp_path / name
        sh(["git", "clone", "-q", f"file://{w.bare}", str(clone)], tmp_path)
        repo.fetch(clone)
        clones.append(clone)
    job = next(f for f in repo.found(clones[0]) if ident in f.path)
    for key in ("GIT_COMMITTER_DATE", "GIT_AUTHOR_DATE"):
        monkeypatch.setenv(key, "2026-12-13T05:00:00Z")
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "t")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@example.invalid")
    same = {"state": "running", "worker": "macjob:compute:one-host", "started": "2026-12-13T05:00:00Z"}
    assert [repo.put(clone, job.commit, same, None) for clone in clones] == [True, False]


def run_workers(w: World, configs: list[Path]) -> list[subprocess.CompletedProcess[str]]:
    results: list[subprocess.CompletedProcess[str]] = []

    def one(config: Path) -> None:
        env = {**w.env, "MACJOB_CONFIG": str(config)}
        results.append(
            subprocess.run(
                [sys.executable, "-m", "macjob", "worker", "--once"],
                cwd=w.dev,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        )

    threads = [threading.Thread(target=one, args=(c,)) for c in configs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_two_workers_never_drive_one_device_at_once(tmp_path: Path) -> None:
    w = World(tmp_path)
    idents = [w.enqueue("--device", "pixel", "--entry", "slow") for _ in range(3)]
    second = tmp_path / "worker2.toml"
    second.write_text((tmp_path / "worker.toml").read_text().replace(str(tmp_path / "ws"), str(tmp_path / "ws2")))
    for _ in range(10):
        run_workers(w, [tmp_path / "worker.toml", second])
        if all(w.answer(i)[0] == 0 for i in idents):
            break
    assert all(w.answer(i)[0] == 0 for i in idents)
    spans: dict[str, list[float]] = {}
    for line in w.mark.read_text().splitlines():
        _, ident, at = line.split()
        spans.setdefault(ident, []).append(float(at))
    assert sorted(spans) == sorted(idents)
    ordered = sorted(spans.values())
    assert all(len(span) == 2 for span in ordered)
    for before, after in itertools.pairwise(ordered):
        assert before[1] <= after[0], f"two pixel jobs overlapped: {ordered}"


def test_workers_sharing_one_workspace_take_turns_on_its_clone(tmp_path: Path) -> None:
    w = World(tmp_path)
    idents = [w.enqueue("--device", "compute", "--entry", "hello") for _ in range(3)]
    results = run_workers(w, [tmp_path / "worker.toml", tmp_path / "worker.toml"])
    assert [r.returncode for r in results] == [0, 0], [r.stdout + r.stderr for r in results]
    ran = [line.split()[0] for line in w.mark.read_text().splitlines()]
    assert sorted(ran) == sorted(idents)


def test_a_commit_adding_two_jobs_is_refused_whole(tmp_path: Path) -> None:
    w = World(tmp_path)
    sh(["git", "checkout", "-q", "-B", "claude/x"], w.dev)
    folder = w.dev / ".macjobs"
    folder.mkdir()
    for ident in ("pair-one", "pair-two"):
        (folder / f"{ident}.json").write_text(json.dumps(job(ident)))
    sh(["git", "add", "-A"], w.dev, w.env)
    sh(["git", "commit", "-qm", "two jobs"], w.dev, w.env)
    sh(["git", "push", "-q", "-u", "origin", "HEAD"], w.dev, w.env)
    assert w.macjob("worker", "--once").returncode == 0
    for ident in ("pair-one", "pair-two"):
        code, found = w.answer(ident)
        assert code == 1 and found is not None and found["state"] == "refused"
        assert "pair-one" in found["problems"][0] and "pair-two" in found["problems"][0]
    assert not w.mark.exists()


def test_once_fails_when_a_repo_cannot_be_fetched(tmp_path: Path) -> None:
    w = World(tmp_path)
    config = tmp_path / "worker.toml"
    config.write_text(config.read_text().replace(f'"{REPO}"', f'"{REPO}", "djdk-inc/missing"'))
    done = w.macjob("worker", "--once")
    assert done.returncode == 1
    assert "djdk-inc/missing" in done.stdout + done.stderr
