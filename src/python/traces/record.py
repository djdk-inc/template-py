import builtins
import contextlib
import hmac
import io
import json
import os
import re
import subprocess
import sys
import tomllib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO, cast

from traces.redact import PLACEHOLDER, REPLAY_BASE, Json, Redactor, digest, flatten, key_id, trace_key

FORMAT = "traces/1"
TOO_DEEP = "<nested too deep to keep>"
HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
FR_TITLE = re.compile(r"FR-0*(\d+)\b")
FR_VERSION = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?Version(?:\*\*)?\s*:\s*(?:\*\*)?\s*v?(\d+)\b", re.IGNORECASE)
FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
FR_ID = re.compile(r"FR-?0*(\d+)", re.IGNORECASE)


class Diverged(BaseException):
    def __init__(self, message: str, beyond: bool = False) -> None:
        super().__init__(message)
        self.beyond = beyond


ANTICIPATED = (RuntimeError, ValueError, LookupError, OSError)


class ReplayedError(RuntimeError):
    def __init__(self, kind: str, message: str, status: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


def error_parts(error: Exception) -> tuple[str, str, str]:
    if isinstance(error, ReplayedError):
        return error.kind, str(error), error.status
    return type(error).__name__, str(error), "fail" if isinstance(error, ANTICIPATED) else "crash"


def error_entry(error: Exception, redactor: Redactor) -> dict[str, Json]:
    kind, message, status = error_parts(error)
    where = type(error)
    origin = getattr(error, "origin", f"{where.__module__}:{where.__qualname__}")
    entry: dict[str, Json] = {
        "error": redactor.text(message),
        "error_type": kind,
        "error_class": origin,
        "error_status": status,
    }
    attrs = {k: v for k, v in vars(error).items() if not k.startswith("_") and k != "origin"}
    if attrs and not isinstance(error, ReplayedError):
        entry["error_attrs"] = redactor.value(plain(attrs))
    return entry


def rebuild(entry: dict[str, Json]) -> Exception:
    message, kind, status = str(entry["error"]), str(entry.get("error_type")), str(entry.get("error_status"))
    module, _, qualname = str(entry.get("error_class") or f"builtins:{kind}").partition(":")
    try:
        found: object = builtins if module == "builtins" else sys.modules[module]
        for part in qualname.split("."):
            found = getattr(found, part)
        if isinstance(found, type) and issubclass(found, Exception) and found.__name__ == kind:
            try:
                error = found(message)
            except Exception:
                error = found.__new__(found, message)
                error.args = (message,)
            attrs = entry.get("error_attrs")
            for key, value in (attrs if isinstance(attrs, dict) else {}).items():
                with contextlib.suppress(AttributeError, TypeError):
                    setattr(error, key, value)
            if error_parts(error)[2] == status and str(error) == message:
                return error
    except Exception:
        pass
    return ReplayedError(kind, message, status)


def fr_id(text: str) -> str:
    found = FR_ID.fullmatch(text.strip())
    if found is None:
        raise ValueError(f"not an FR id: {text!r}")
    return f"FR-{int(found[1])}"


def fr_versions(product: Path) -> dict[str, int]:
    if not product.is_file():
        return {}
    text = FENCE.sub("", product.read_text(encoding="utf-8"))
    versions: dict[str, int] = {}
    current: tuple[str, int] | None = None
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            level = len(heading[1])
            if current and level <= current[1]:
                current = None
            title = FR_TITLE.match(heading[2].strip())
            if title and current is None:
                current = (f"FR-{int(title[1])}", level)
                versions.setdefault(current[0], 1)
            continue
        found = FR_VERSION.search(line)
        if current and found:
            versions[current[0]] = int(found[1])
    return versions


def project_root(start: Path | None = None) -> Path:
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / "pyproject.toml").is_file():
            return folder
    return here


def settings(root: Path) -> dict[str, Any]:
    path = root / "pyproject.toml"
    if not path.is_file():
        return {}
    tool = cast(dict[str, Any], tomllib.loads(path.read_text(encoding="utf-8")).get("tool", {}))
    return cast(dict[str, Any], tool.get("traces", {}))


def traces_dir(root: Path) -> Path:
    configured = os.environ.get("TRACES_DIR") or settings(root).get("dir", "work/traces")
    path = Path(str(configured)).expanduser()
    return path if path.is_absolute() else root / path


def product_path(root: Path) -> Path:
    return root / str(settings(root).get("product", "PRODUCT.md"))


def git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False, env=git_env())


def source_commit(root: Path) -> str | None:
    done = git(root, "rev-parse", "HEAD")
    return done.stdout.strip() or None if done.returncode == 0 else None


def build_id(root: Path) -> str:
    done = git(root, "rev-parse", "--short=12", "HEAD")
    return done.stdout.strip() or "unknown"


def plain(value: object) -> Json:
    try:
        return cast(Json, json.loads(json.dumps(value, default=str)))
    except RecursionError:
        return TOO_DEEP


@dataclass
class Matcher:
    binding: dict[str, str] = field(default_factory=lambda: {})
    base: int = REPLAY_BASE
    served: set[str] = field(default_factory=lambda: set())
    digests: dict[str, str] = field(default_factory=lambda: {})
    key: bytes | None = None
    origin: dict[str, tuple[str, str]] = field(default_factory=lambda: {})

    def keyed(self) -> bool:
        return self.key is not None and bool(self.digests)

    def holds(self, recorded: str, value: str) -> bool:
        assert self.key is not None
        kind = recorded[1:-1].rsplit("-", 1)[0]
        want = self.digests.get(recorded)
        return want is not None and hmac.compare_digest(want, digest(self.key, kind, value))

    def same(self, built: Json, recorded: Json) -> bool:
        trial = dict(self.binding)
        if not self.walk(built, recorded, trial):
            return False
        self.binding = trial
        return True

    def walk(self, built: Json, recorded: Json, trial: dict[str, str]) -> bool:
        if isinstance(built, dict) and isinstance(recorded, dict):
            return built.keys() == recorded.keys() and all(self.walk(built[k], recorded[k], trial) for k in built)
        if isinstance(built, list) and isinstance(recorded, list):
            pairs = zip(built, recorded, strict=False)
            return len(built) == len(recorded) and all(self.walk(a, b, trial) for a, b in pairs)
        if isinstance(built, str) and isinstance(recorded, str):
            return self.text(built, recorded, trial)
        return type(built) is type(recorded) and built == recorded

    def text(self, built: str, recorded: str, trial: dict[str, str]) -> bool:
        if built == recorded:
            return True
        ours = re.split(f"({PLACEHOLDER.pattern})", built)
        theirs = re.split(f"({PLACEHOLDER.pattern})", recorded)
        if len(ours) == len(theirs) and all(a == b for a, b in zip(ours[::2], theirs[::2], strict=True)):
            attempt = dict(trial)
            if all(self.pair(a, b, attempt) for a, b in zip(ours[1::2], theirs[1::2], strict=True)):
                trial.update(attempt)
                return True
        if not self.keyed() or len(theirs) == 1:
            return False
        pattern = "".join(re.escape(part) if i % 2 == 0 else "(.+?)" for i, part in enumerate(theirs))
        found = re.fullmatch(pattern, built, flags=re.DOTALL)
        if found is None:
            return False
        attempt = dict(trial)
        for got, b in zip(found.groups(), theirs[1::2], strict=True):
            if PLACEHOLDER.fullmatch(got):
                if not self.pair(got, b, attempt):
                    return False
            elif PLACEHOLDER.search(got) or not self.holds(b, got):
                return False
        trial.update(attempt)
        return True

    def pair(self, a: str, b: str, trial: dict[str, str]) -> bool:
        kind, number = a[1:-1].rsplit("-", 1)
        if int(number) <= self.base:
            return a == b
        if not b.startswith(f"<{kind}-") or trial.get(a, b) != b or (a not in trial and b in trial.values()):
            return False
        if self.keyed() and b in self.digests and a in self.origin:
            if not self.holds(b, self.origin[a][1]):
                return False
        elif b in self.served:
            return False
        trial[a] = b
        return True


@dataclass
class Recorder:
    redactor: Redactor = field(default_factory=Redactor)
    tape: dict[str, list[dict[str, Json]]] | None = None
    matcher: Matcher = field(default_factory=Matcher)
    reads: list[dict[str, Json]] = field(default_factory=lambda: [])
    calls: list[dict[str, Json]] = field(default_factory=lambda: [])
    clock: list[dict[str, Json]] = field(default_factory=lambda: [])
    side_effects: int = 0
    step: int = 0

    @property
    def replaying(self) -> bool:
        return self.tape is not None

    def next_on_tape(self, kind: str, index: int, want: dict[str, Json]) -> dict[str, Json]:
        assert self.tape is not None
        recorded = self.tape.get(kind, [])
        if index >= len(recorded):
            raise Diverged(f"{kind[:-1]} {index + 1}: the build asked for {want}, the trace has no more {kind}", True)
        entry = recorded[index]
        got = {k: entry.get(k) for k in want}
        if not self.matcher.same(cast(Json, want), cast(Json, got)):
            raise Diverged(f"{kind[:-1]} {index + 1}: the build asked for {want}, the trace has {got}")
        self.in_order(kind[:-1] if kind != "clock" else kind, index, entry)
        return entry

    def in_order(self, label: str, index: int, entry: dict[str, Json]) -> None:
        step = entry.get("step")
        if isinstance(step, int) and not isinstance(step, bool) and step != self.step:
            raise Diverged(
                f"order: the build made {label} {index + 1} as step {self.step + 1}, the trace as step {step + 1}"
            )
        self.step += 1

    def stamp(self) -> int:
        self.step += 1
        return self.step - 1

    def read[T](self, source: str, key: str, fetch: Callable[[], T]) -> T:
        want: dict[str, Json] = {"source": source, "key": self.redactor.text(key)}
        if self.replaying:
            entry = self.next_on_tape("reads", len(self.reads), want)
            self.reads.append(entry)
            if "error" in entry:
                raise rebuild(entry)
            return cast(T, entry.get("value"))
        try:
            value = fetch()
        except Exception as error:
            self.reads.append({"step": self.stamp(), **want, **error_entry(error, self.redactor)})
            raise
        self.reads.append({"step": self.stamp(), **want, "value": self.redactor.value(plain(value), key)})
        return value

    def call[T](self, tool: str, args: dict[str, object], do: Callable[[], T]) -> T:
        want: dict[str, Json] = {"tool": tool, "args": self.redactor.value(plain(args))}
        if self.replaying:
            entry = self.next_on_tape("calls", len(self.calls), want)
            self.calls.append(entry)
            if "error" in entry:
                raise rebuild(entry)
            return cast(T, entry.get("result"))
        self.side_effects += 1
        try:
            result = do()
        except Exception as error:
            self.calls.append({"step": self.stamp(), **want, **error_entry(error, self.redactor)})
            raise
        self.calls.append({"step": self.stamp(), **want, "result": self.redactor.value(plain(result))})
        return result

    def now(self) -> datetime:
        if self.replaying:
            assert self.tape is not None
            recorded = self.tape.get("clock", [])
            index = len(self.clock)
            if index >= len(recorded):
                raise Diverged(f"clock {index + 1}: the build read the clock more often than the trace", True)
            self.in_order("clock", index, recorded[index])
            self.clock.append(recorded[index])
            return datetime.fromisoformat(str(recorded[index]["at"]))
        moment = datetime.now(UTC)
        self.clock.append({"step": self.stamp(), "at": moment.isoformat()})
        return moment


@dataclass
class Outcome:
    status: str
    result: Json
    stdout: str
    error: str | None
    value: object = None
    exit: BaseException | None = None


class Tee(io.StringIO):
    def __init__(self, echo: TextIO | None) -> None:
        super().__init__()
        self.echo = echo

    def write(self, s: str) -> int:
        if self.echo is not None:
            self.echo.write(s)
            self.echo.flush()
        return super().write(s)


def execute(command: Callable[..., object], recorder: Recorder, inputs: dict[str, Json], echo: bool = False) -> Outcome:
    out = Tee(sys.stdout if echo else None)
    clean = recorder.redactor
    try:
        with contextlib.redirect_stdout(out):
            result = command(recorder, **inputs)
    except Diverged:
        raise
    except SystemExit as stop:
        failed = stop.code not in (0, None)
        text = clean.text(f"SystemExit: {stop.code}") if failed else None
        return Outcome("fail" if failed else "ok", None, clean.text(out.getvalue()), text, None, stop)
    except KeyboardInterrupt as stop:
        return Outcome("crash", None, clean.text(out.getvalue()), "KeyboardInterrupt: ", None, stop)
    except Exception as error:
        code = getattr(error, "exit_code", None)
        if type(error).__name__ in ("Exit", "Abort") and isinstance(code, int):
            text = clean.text(f"{type(error).__name__}: {code}") if code else None
            return Outcome("fail" if code else "ok", None, clean.text(out.getvalue()), text, None, error)
        kind, message, status = error_parts(error)
        return Outcome(status, None, clean.text(out.getvalue()), clean.text(f"{kind}: {message}"))
    return Outcome("ok", clean.value(plain(result)), clean.text(out.getvalue()), None, result)


def run(
    name: str,
    command: Callable[..., object],
    inputs: dict[str, object] | None = None,
    frs: list[str] | None = None,
    root: Path | None = None,
) -> tuple[Outcome, Path]:
    base = project_root(root)
    redactor = Redactor()
    recorder = Recorder(redactor=redactor)
    product = product_path(base)
    current = fr_versions(product)
    unknown = [fr_id(f) for f in frs or [] if product.is_file() and fr_id(f) not in current]
    if unknown:
        raise ValueError(f"{', '.join(unknown)} not in {product.name}; a trace names only FRs that exist")
    tagged = {fr_id(f): current.get(fr_id(f), 1) for f in frs or []}
    clean_inputs = cast(dict[str, Json], redactor.value(plain(inputs or {})))
    started = datetime.now(UTC)
    outcome = execute(command, recorder, cast(dict[str, Json], plain(inputs or {})), echo=True)
    run_id = f"{started.strftime('%Y%m%dT%H%M%S')}-{name}-{uuid.uuid4().hex[:6]}"
    document: dict[str, Json] = {
        "format": FORMAT,
        "run": run_id,
        "command": name,
        "started": started.isoformat(),
        "build": build_id(base),
        "frs": cast(dict[str, Json], tagged),
        "inputs": clean_inputs,
        "reads": cast(list[Json], recorder.reads),
        "calls": cast(list[Json], recorder.calls),
        "clock": cast(list[Json], recorder.clock),
        "outcome": outcome.status,
        "result": outcome.result,
        "stdout": outcome.stdout,
        "error": outcome.error,
        "redacted": cast(dict[str, Json], dict(redactor.counts)),
    }
    if (commit := source_commit(base)) is not None:
        document["commit"] = commit
    for key in ("inputs", "reads", "calls", "result", "stdout", "error"):
        document[key] = redactor.value(document[key])
    document["redacted"] = cast(dict[str, Json], dict(redactor.counts))
    key = trace_key(create=True)
    if key is not None:
        document["key_id"] = key_id(key)
        document["digests"] = cast(dict[str, Json], redactor.digests(key, PLACEHOLDER.findall(flatten(document))))
    outcome.result = document["result"]
    outcome.stdout = str(document["stdout"])
    outcome.error = cast(str | None, document["error"])
    folder = traces_dir(base)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{run_id}.json"
    path.write_text(json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if outcome.exit is not None:
        raise outcome.exit
    return outcome, path
