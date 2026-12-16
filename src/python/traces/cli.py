import json
import sys
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Annotated, Any, cast

import typer

from traces.mine import Mined, mine, report
from traces.record import fr_versions, product_path, project_root, settings, traces_dir
from traces.replay import replay, resolve

FOLDER = "traces folder; default: dir under tool.traces in pyproject.toml"
SAMPLE = 2
app = typer.Typer(
    add_completion=False, no_args_is_help=True, help="Record, replay and mine traces. Guide: docs/traces.md"
)


def commands_of(root: Path) -> dict[str, str]:
    found = settings(root).get("commands", {})
    return {str(k): str(v) for k, v in cast(dict[str, object], found).items()}


@app.command(name="replay")
def replay_command(
    folder: Annotated[Path | None, typer.Argument(help=FOLDER)] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
    sample: Annotated[int, typer.Option(min=1, help="replay this many traces, picked at random")] = SAMPLE,
    every: Annotated[bool, typer.Option("--all", help="replay every trace in the folder")] = False,
) -> None:
    root = project_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    target = folder or traces_dir(root)
    if folder is not None and not folder.is_dir():
        sys.stderr.write(f"no traces folder at {folder}\n")
        raise typer.Exit(2)
    summary = replay(target, fr_versions(product_path(root)), commands_of(root), None if every else sample, root)
    lines = [json.dumps(summary.as_json(), indent=1)] if as_json else summary.lines()
    sys.stdout.write("\n".join(lines) + "\n")
    raise typer.Exit(summary.exit_code())


@app.command(name="mine")
def mine_command(
    source: Annotated[Path, typer.Argument(help="past run records, read only")],
    adapter: Annotated[str, typer.Option(help="module:function yielding traces.Mined per run")],
    out: Annotated[Path, typer.Option(help="where the mined traces/1 cases go")],
) -> None:
    root = project_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    function = cast(Callable[[Path], Iterable[Mined | dict[str, Any]]], resolve(adapter))
    written = mine(source, function, out)
    sys.stdout.write("\n".join([f"mined {len(written)} runs into {out}", *report(out)]) + "\n")


@app.command(name="report")
def report_command(folder: Annotated[Path | None, typer.Argument()] = None) -> None:
    sys.stdout.write("\n".join(report(folder or traces_dir(project_root()))) + "\n")
