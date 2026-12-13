import contextlib
import io
import json
import os
import re
import subprocess
import tomllib
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from traces.redact import Json, Redactor

FORMAT = "traces/1"
FR_HEADING = re.compile(r"^#{2,4} FR-0*(\d+)\b(.*?)(?=^#{1,4} |\Z)", re.MULTILINE | re.DOTALL)
FR_VERSION = re.compile(r"\*\*Version:\*\*\s*(\d+)")
FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
FR_ID = re.compile(r"FR-?0*(\d+)", re.IGNORECASE)


class Diverged(BaseException):
    pass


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
    for number, body in FR_HEADING.findall(text):
        found = FR_VERSION.search(body)
        versions[f"FR-{int(number)}"] = int(found[1]) if found else 1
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


def build_id(root: Path) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True, check=False
    )
    return done.stdout.strip() or "unknown"


def plain(value: object) -> Json:
    return cast(Json, json.loads(json.dumps(value, default=str)))


@dataclass
class Recorder:
    redactor: Redactor = field(default_factory=Redactor)
    tape: dict[str, list[dict[str, Json]]] | None = None
    reads: list[dict[str, Json]] = field(default_factory=lambda: [])
    calls: list[dict[str, Json]] = field(default_factory=lambda: [])
    clock: list[dict[str, Json]] = field(default_factory=lambda: [])
    side_effects: int = 0

    @property
    def replaying(self) -> bool:
        return self.tape is not None

    def next_on_tape(self, kind: str, index: int, want: dict[str, Json]) -> dict[str, Json]:
        assert self.tape is not None
        recorded = self.tape.get(kind, [])
        if index >= len(recorded):
            raise Diverged(f"{kind[:-1]} {index + 1}: the build asked for {want}, the trace has no more {kind}")
        entry = recorded[index]
        got = {k: entry.get(k) for k in want}
        if got != want:
            raise Diverged(f"{kind[:-1]} {index + 1}: the build asked for {want}, the trace has {got}")
        return entry

    def read[T](self, source: str, key: str, fetch: Callable[[], T]) -> T:
        want: dict[str, Json] = {"source": source, "key": self.redactor.text(key)}
        if self.replaying:
            entry = self.next_on_tape("reads", len(self.reads), want)
            self.reads.append(entry)
            return cast(T, entry.get("value"))
        value = fetch()
        self.reads.append({**want, "value": self.redactor.value(plain(value), key)})
        return value

    def call[T](self, tool: str, args: dict[str, object], do: Callable[[], T]) -> T:
        want: dict[str, Json] = {"tool": tool, "args": self.redactor.value(plain(args))}
        if self.replaying:
            entry = self.next_on_tape("calls", len(self.calls), want)
            self.calls.append(entry)
            if "error" in entry:
                raise ReplayedError(str(entry.get("error_type")), str(entry["error"]), str(entry.get("error_status")))
            return cast(T, entry.get("result"))
        self.side_effects += 1
        try:
            result = do()
        except Exception as error:
            kind, message, status = error_parts(error)
            self.calls.append(
                {**want, "error": self.redactor.text(message), "error_type": kind, "error_status": status}
            )
            raise
        self.calls.append({**want, "result": self.redactor.value(plain(result))})
        return result

    def now(self) -> datetime:
        if self.replaying:
            assert self.tape is not None
            recorded = self.tape.get("clock", [])
            index = len(self.clock)
            if index >= len(recorded):
                raise Diverged(f"clock {index + 1}: the build read the clock more often than the trace")
            self.clock.append(recorded[index])
            return datetime.fromisoformat(str(recorded[index]["at"]))
        moment = datetime.now(UTC)
        self.clock.append({"at": moment.isoformat()})
        return moment


@dataclass
class Outcome:
    status: str
    result: Json
    stdout: str
    error: str | None


def execute(command: Callable[..., object], recorder: Recorder, inputs: dict[str, Json]) -> Outcome:
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            result = command(recorder, **inputs)
    except Diverged:
        raise
    except Exception as error:
        kind, message, status = error_parts(error)
        text = recorder.redactor.text(f"{kind}: {message}")
        return Outcome(status, None, recorder.redactor.text(out.getvalue()), text)
    return Outcome("ok", recorder.redactor.value(plain(result)), recorder.redactor.text(out.getvalue()), None)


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
    current = fr_versions(product_path(base))
    tagged = {fr_id(f): current.get(fr_id(f), 1) for f in frs or []}
    clean_inputs = cast(dict[str, Json], redactor.value(plain(inputs or {})))
    started = datetime.now(UTC)
    outcome = execute(command, recorder, cast(dict[str, Json], plain(inputs or {})))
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
    for key in ("inputs", "reads", "calls", "result", "stdout", "error"):
        document[key] = redactor.value(document[key])
    document["redacted"] = cast(dict[str, Json], dict(redactor.counts))
    folder = traces_dir(base)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{run_id}.json"
    path.write_text(json.dumps(document, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return outcome, path
