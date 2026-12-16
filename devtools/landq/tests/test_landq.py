from __future__ import annotations

import io
import os
import plistlib
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from landq import launchd, main
from landq.config import Config, Device
from landq.config import parse as parse_config
from landq.engine import SIGNATURE, SSH, Landq
from landq.queuefile import Entry, parse
from landq.runner import Result, SubprocessRunner

READY = "ready-probe"
SYNC = "uv sync --frozen"
DOCS = re.compile(r"(\.md|\.txt)$|^skills/")
PIXEL = Device("Pixel", READY, "plug in and unlock the Pixel")


def git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True)
    return done.stdout


class Fake:
    def __init__(self) -> None:
        self.real = SubprocessRunner()
        self.calls: list[tuple[list[str], Path | None, dict[str, str]]] = []
        self.notes: list[str] = []
        self.sleeps: list[float] = []
        self.bodies: list[str] = []
        self.titles: list[str] = []
        self.ready: Callable[[], bool] = lambda: True
        self.on_eval: Callable[[str], int] = lambda command: 0
        self.on_land: Callable[[str], int] = lambda branch: 0
        self.on_sleep: Callable[[], None] = lambda: None
        self.evals: list[str] = []

    def run(
        self,
        argv: Sequence[str],
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdin: str | None = None,
        log: Path | None = None,
    ) -> Result:
        self.calls.append((list(argv), cwd, dict(env or {})))
        head = argv[0]
        if head == "git" and "push" not in argv:
            return self.real.run(argv, cwd, env, stdin, log)
        if head == "osascript":
            self.notes.append(argv[2])
        if head == "gh" and argv[1] == "pr" and argv[2] == "view":
            return Result(1, "")
        if head == "gh" and argv[2] == "create":
            self.bodies.append(stdin or "")
            self.titles.append(argv[argv.index("--title") + 1])
            return Result(0, "https://example.test/pr/1\n")
        if head == "land":
            return Result(self.on_land(argv[1]), "")
        if head == "sh":
            if argv[2] == READY:
                return Result(0 if self.ready() else 1, "")
            if argv[2] == SYNC:
                return Result(0, "")
            self.evals.append(argv[2])
            return Result(self.on_eval(argv[2]), "")
        return Result(0, "")

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.on_sleep()


class World:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.err = io.StringIO()
        origin = tmp / "origin.git"
        git(tmp, "init", "-q", "--bare", "-b", "main", str(origin))
        self.repo = tmp / "repo"
        git(tmp, "clone", "-q", str(origin), str(self.repo))
        git(self.repo, "config", "user.email", "t@example.test")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "checkout", "-q", "-b", "main")
        (self.repo / "README.md").write_text("base\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")
        git(self.repo, "push", "-q", "origin", "main")

    def branch(self, name: str, files: dict[str, str], message: str = "subject\n\nbody line") -> Path:
        tree = self.tmp / "trees" / name
        git(self.repo, "worktree", "add", "-q", "-b", name, str(tree), "origin/main")
        for rel, text in files.items():
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            (tree / rel).write_text(text)
        git(tree, "add", ".")
        git(tree, "commit", "-q", "-m", message)
        return tree

    def engine(self, fake: Fake, device: Device | None = None, skip: re.Pattern[str] | None = DOCS) -> Landq:
        return Landq(
            fake,
            self.repo,
            Config(skip, SYNC, device),
            self.tmp / "state",
            err=self.err,
            poll=1.0,
            watch=0.01,
        )

    def status(self) -> str:
        return (self.tmp / "state" / "STATUS").read_text()

    def log(self) -> str:
        return (self.tmp / "state" / "log").read_text()


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_a_queue_file_gives_one_entry_per_branch_and_ignores_comments_and_blanks() -> None:
    text = "# header\n\nfr1 uv run eval fr1\n  fr2 -  \nfr3\n"
    assert parse(text) == [Entry("fr1", "uv run eval fr1"), Entry("fr2", None), Entry("fr3", None)]


def test_a_branch_changing_only_docs_lands_without_a_live_eval(world: World) -> None:
    world.branch("docs", {"notes.md": "x\n", "skills/a/SKILL.md": "y\n"})
    fake = Fake()
    outcome = world.engine(fake).run([Entry("docs", "eval docs")])
    assert outcome == {"docs": "landed"}
    assert fake.evals == []
    assert f"Live eval: skipped (docs/text/skills/evals only)\n\n{SIGNATURE}" in fake.bodies[0]


def test_a_branch_changing_any_code_path_runs_its_live_eval_and_records_it_in_the_pr(world: World) -> None:
    world.branch("code", {"notes.md": "x\n", "src/app.py": "y = 1\n"})
    fake = Fake()
    outcome = world.engine(fake).run([Entry("code", "eval code")])
    assert outcome == {"code": "landed"}
    assert fake.evals == ["eval code"]
    assert fake.titles == ["subject"]
    assert fake.bodies[0].startswith("body line\n\nLive eval: PASS `eval code`\n\n" + SIGNATURE)
    push = next(call for call in fake.calls if "push" in call[0])
    assert push[0] == ["git", "push", "--force-with-lease", "origin", "HEAD:refs/heads/code"]
    assert push[2] == {"GIT_SSH_COMMAND": SSH}
    assert ["land", "code"] in [call[0] for call in fake.calls]


def test_a_code_branch_whose_queue_line_has_no_live_eval_is_failed_not_landed(world: World) -> None:
    world.branch("code", {"src/app.py": "y = 1\n"})
    fake = Fake()
    assert world.engine(fake).run([Entry("code", None)]) == {"code": "failed"}
    assert not any(call[0][0] == "land" for call in fake.calls)
    assert "FAILED code:" in world.status()


def test_a_branch_already_on_origin_main_is_skipped_and_nothing_runs(world: World) -> None:
    tree = world.branch("done", {"a.md": "x\n"})
    git(tree, "push", "-q", "origin", "HEAD:main")
    fake = Fake()
    assert world.engine(fake).run([Entry("done", None)]) == {"done": "skipped"}
    heads = {call[0][0] for call in fake.calls}
    assert not heads & {"land", "gh"}
    assert not any("push" in call[0] or "rebase" in call[0] for call in fake.calls)
    assert "SKIPPED done" in world.status()


def test_a_device_that_is_not_ready_is_reported_once_then_polled_quietly_and_the_branch_resumes(world: World) -> None:
    world.branch("code", {"src/app.py": "y = 1\n"})
    fake = Fake()
    polls = {"left": 4}
    fake.ready = lambda: polls["left"] <= 0

    def tick() -> None:
        polls["left"] -= 1

    fake.on_sleep = tick
    outcome = world.engine(fake, PIXEL).run([Entry("code", "eval code")])
    waiting = "WAITING code: Pixel not ready (plug in and unlock the Pixel)"
    assert outcome == {"code": "landed"}
    assert len([n for n in fake.notes if waiting in n]) == 1
    assert len([n for n in fake.notes if "WAITING" in n]) == 1
    assert world.log().count(waiting) == 1
    assert world.err.getvalue().count(waiting) == 1
    assert len(fake.sleeps) == 4
    assert fake.evals == ["eval code"]


def test_a_device_that_drops_during_the_eval_gets_the_eval_retried_and_the_branch_lands(world: World) -> None:
    world.branch("code", {"src/app.py": "y = 1\n"})
    fake = Fake()
    state = {"up": True, "runs": 0}
    fake.ready = lambda: bool(state["up"])

    def evaluate(command: str) -> int:
        state["runs"] += 1
        if state["runs"] == 1:
            state["up"] = False
            return 1
        return 0

    fake.on_eval = evaluate
    fake.on_sleep = lambda: state.update(up=True)
    assert world.engine(fake, PIXEL).run([Entry("code", "eval code")]) == {"code": "landed"}
    assert state["runs"] == 2
    assert len([n for n in fake.notes if "DEVICE LOST" in n]) == 1


def test_a_device_that_drops_in_all_three_tries_fails_the_branch_with_its_log_path(world: World) -> None:
    world.branch("code", {"src/app.py": "y = 1\n"})
    fake = Fake()
    state = {"up": True}
    fake.ready = lambda: bool(state["up"])

    def evaluate(command: str) -> int:
        state["up"] = False
        return 1

    fake.on_eval = evaluate
    fake.on_sleep = lambda: state.update(up=True)
    assert world.engine(fake, PIXEL).run([Entry("code", "eval code")]) == {"code": "failed"}
    assert len(fake.evals) == 3
    assert not any(call[0][0] == "land" for call in fake.calls)
    assert (
        f"FAILED code: the Pixel dropped in all 3 tries of `eval code` (log {world.tmp / 'state' / 'live-code.log'})"
        in world.status()
    )


def test_a_branch_whose_land_fails_is_marked_failed_and_the_queue_lands_the_next_branch(world: World) -> None:
    world.branch("first", {"a.md": "x\n"})
    world.branch("second", {"b.md": "y\n"})
    fake = Fake()
    fake.on_land = lambda branch: 1 if branch == "first" else 0
    outcome = world.engine(fake).run([Entry("first", None), Entry("second", None)])
    assert outcome == {"first": "failed", "second": "landed"}
    status = world.status().splitlines()
    assert status[0] == "DONE: 1 landed, 0 skipped, 1 failed"
    assert f"FAILED first: land failed (exit 1) (log {world.tmp / 'state' / 'land-first.log'})" in status
    assert any(line.startswith("LANDED second") for line in status)


def test_a_failed_live_eval_with_the_device_ready_fails_the_branch_after_one_try(world: World) -> None:
    world.branch("code", {"src/app.py": "y = 1\n"})
    fake = Fake()
    fake.on_eval = lambda command: 1
    assert world.engine(fake, PIXEL).run([Entry("code", "eval code")]) == {"code": "failed"}
    assert fake.evals == ["eval code"]


def test_the_config_reads_skip_live_sync_and_device_with_the_default_sync() -> None:
    config = parse_config({"skip_live": r"\.md$", "device": {"name": "Pixel", "ready": "true", "hint": "h"}})
    assert config.sync == "uv sync --frozen"
    assert config.skip_live is not None and config.skip_live.search("a.md")
    assert config.device == Device("Pixel", "true", "h")


def test_the_plist_runs_at_load_and_restarts_only_after_a_crash_with_the_tools_on_path(tmp_path: Path) -> None:
    fake = Fake()
    repo = tmp_path / "myrepo"
    repo.mkdir()
    queue = tmp_path / "q"
    queue.write_text("b -\n")
    assert launchd.install(fake, "myrepo", repo, queue, tmp_path).code == 0
    plist = plistlib.loads((tmp_path / "Library" / "LaunchAgents" / "inc.djdk.landq.myrepo.plist").read_bytes())
    path = plist["EnvironmentVariables"]["PATH"].split(":")
    assert plist["Label"] == "inc.djdk.landq.myrepo"
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False}
    assert str(tmp_path / ".local" / "bin") in path and "/opt/homebrew/bin" in path
    assert plist["EnvironmentVariables"]["UV_CACHE_DIR"] == str(tmp_path / ".cache" / "uv")
    assert plist["ProgramArguments"][1:] == ["-m", "landq", "run", str(repo)]
    assert (tmp_path / ".local" / "state" / "landq" / "myrepo" / "queue").read_text() == "b -\n"
    verbs = [call[0][1] for call in fake.calls if call[0][0] == "launchctl"]
    assert verbs == ["bootout", "bootstrap"]


def test_stop_unloads_the_agent_and_removes_its_plist(tmp_path: Path) -> None:
    fake = Fake()
    repo = tmp_path / "myrepo"
    repo.mkdir()
    queue = tmp_path / "q"
    queue.write_text("b -\n")
    launchd.install(fake, "myrepo", repo, queue, tmp_path)
    out = io.StringIO()
    assert main(["stop", str(repo)], out=out, runner=fake, home=tmp_path) == 0
    assert not (tmp_path / "Library" / "LaunchAgents" / "inc.djdk.landq.myrepo.plist").exists()
    assert fake.calls[-1][0][:2] == ["launchctl", "bootout"]
