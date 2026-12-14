"""frlint: every FR in a PRODUCT.md carries the FR contract (directive 31, PRODUCT.md FR-12).

    frlint [PRODUCT.md | PRODUCT ...] [--root DIR] [--workspace DIR] [--all] [--check]

A directory argument is a PRODUCT/ folder, read by frlint.folder (one folder per FR, the FR page in HTML, README.md
generated). With no argument frlint reads whichever of PRODUCT.md and PRODUCT/ the repo has, both when both: existing
PRODUCT.md files stay as they are and new FRs go in PRODUCT/. The rest of this note is the PRODUCT.md reader.

Each FR heading (`## FR-n`, `### FR-n`, `#### FR-n`, or `FR-NNN` before `land` numbers it, outside code fences) is
read in one of two shapes. The list shape, each field a `- **Name:** value` line, needs

    Outcome, Workflow, Substrate, Owner inputs, Acceptance, Status, PR, Eval, Live eval

The workshop shape (directive 46, template-py's FR template) puts each field at the start of its own line,
`**Name:** value` or `**Name** (note)` with its body on the lines below, and may carry several `**Name:**` fields on
one line split by ` · `. An FR with a Dependencies or Scope field is in this shape and needs

    Outcome, Workflow, Acceptance, Status, PR, Eval, Live eval, Dependencies, Scope

and, once it is workshopped, building or done, also Nouns and verbs, How it works, System and data flow and its
Eval plan (the `**Eval**` block). Dependencies is `none` or each one marked ready, Claude sets it up, or you, once;
an `owner input <n>` named there counts as that item's need. A workshopped or building FR names its fixture eval.

Workflow names a `W<n>` heading in the same file whose diagram tags a step with this FR. Substrate is one or more of cloud, mac, device, owner, each but
cloud with its reason in brackets. Owner inputs is `none` or the numbers of items in the file's `## Owner inputs`
list; every item there is needed by some FR and says `waiting` or `given`, and an FR on the owner substrate names
at least one. Status is `done`, `open`, `workshopped`, `building`, any of them with `(<what is missing>)`, or `dropped (<who, when,
why>)`, which needs no other field. Eval is the recorded-fixture eval a cloud
session runs; Live eval runs against the real system and says `read-only` or `writes`. Each eval is `none yet` or
names files that exist: a path in backticks, a bare `.py`/`.ts`/`.tsx`/`.sh` path, a link, or a github.com/djdk-inc/<repo>/blob URL; a path after
`djdk-inc/<other>` is looked up in the sibling checkout <workspace>/<other> and reported unchecked when that
checkout is absent. A `done` FR has a PR URL and both evals. An open FR whose status counts more than 3
clean-room rounds is past the cap (directive 39) and is a gap.

Known gaps are listed in the repo's pyproject.toml as `[tool.frlint] known = ["FR2 live-eval", ...]`, or in a
repo without one in package.json as `"frlint": {"known": [...]}`: they print
as known and do not fail; a new gap fails, and so does a known entry that no longer matches a gap, so the list only
shrinks. `--all` fails on known gaps too.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

REQUIRED = ("outcome", "workflow", "substrate", "owner inputs", "acceptance", "status", "pr", "eval", "live eval")
WORKSHOP_REQUIRED = ("outcome", "workflow", "acceptance", "status", "pr", "eval", "live eval", "dependencies", "scope")
WORKSHOP_DESIGN = ("nouns and verbs", "how it works", "system and data flow", "eval plan")
WORKSHOP_MARKERS = ("dependencies", "scope")
INLINE = ("status", "pr", "eval", "live eval", "group", "touches", "substrate", "owner inputs", "version")
LABEL = re.compile(r"^\s{0,3}\*\*([A-Za-z][^*]*?)(:)?\*\*(.*)$")
DOT = re.compile(r"\s+·\s+(?=\*\*)")
DEPENDENCY_MARK = re.compile(r"\bready\b|\bclaude sets it up\b|\byou,?\s+once\b", re.IGNORECASE)
OWNER_REF = re.compile(r"\bowner inputs?\s+(\d+)", re.IGNORECASE)
SUBSTRATES = ("cloud", "mac", "device", "owner")
FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
FR_HEADING = re.compile(r"^FR-?(\d+|NNN)\b")
WORKFLOW_HEADING = re.compile(r"^(?:[\d.]+\s+)?W(\d+)\b")
FIELD = re.compile(
    r"^(?:\s{0,3}[-*]\s+\*\*([^*]+?):\*\*|(Outcome|Workflow|Substrate|Owner inputs|Acceptance|Status|PR|Eval|Live eval):)"
    r"\s*(.*)$"
)
OWNER_ITEM = re.compile(r"^(\d+)\.\s+(.*)$")
STATUS = re.compile(r"^(done|open|workshopped|building|dropped)(\s*$|\s+\(|;|:)")
CODE_FILE = re.compile(r"\.(py|ts|tsx|sh)$")
SKIPPED_DIRS = {".git", ".venv", "node_modules", "work", "__pycache__"}
CLEAN_ROOM = re.compile(r"clean[- ]room:?\s*(\d+)\s+rounds?", re.IGNORECASE)
ROUND_CAP = 3
NONE_YET = re.compile(r"^none yet\b", re.IGNORECASE)
NUMBERS = re.compile(r"^\d+(\s*,\s*\d+)*\b")
SPAN = re.compile(r"`([^`]+)`|\]\(([^)\s]+)\)")
GITHUB = re.compile(r"^https?://github\.com/djdk-inc/([\w.-]+)/(?:blob|tree)/[^/]+/(.+?)(?:#.*)?$")
OTHER_REPO = re.compile(r"djdk-inc/([\w.-]+)")
PATHLIKE = re.compile(r"/|\.(py|ts|tsx|sh)$")
WORKFLOW_LABEL = re.compile(r"^\s{0,3}[-*]\s+\*\*W(\d+)\b")
URL = re.compile(r"^[a-z+]+://|^git\+|^www\.")
BARE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:py|ts|tsx|sh))(?![\w/])")


@dataclass
class Fr:
    number: int
    line: int
    fields: dict[str, str] = field(default_factory=lambda: dict[str, str]())

    @property
    def workshop(self) -> bool:
        return any(name in self.fields for name in WORKSHOP_MARKERS)

    @property
    def key(self) -> str:
        return f"FR{self.number}" if self.number else f"FR-NNN@{self.line}"

    @property
    def tag(self) -> re.Pattern[str]:
        return re.compile(rf"\bFR-?0*{self.number}\b" if self.number else r"\bFR-NNN\b")


@dataclass
class Doc:
    frs: list[Fr]
    workflows: set[int]
    workflow_text: dict[int, str]
    owner_section: bool
    owner_items: dict[int, str]


@dataclass(frozen=True)
class Gap:
    key: str
    detail: str

    def line(self) -> str:
        return f"{self.key}: {self.detail}"


@dataclass(frozen=True)
class Place:
    root: Path
    repo: str
    workspace: Path


def parse(text: str) -> Doc:
    frs: list[Fr] = []
    workflows: set[int] = set()
    workflow_text: dict[int, str] = {}
    in_workflow: int | None = None
    workflow_level = 0
    owner_items: dict[int, str] = {}
    owner_section = False
    in_owner = False
    current: Fr | None = None
    current_level = 0
    last_field: str | None = None
    block = False
    fenced = False
    for number, raw in enumerate(text.splitlines(), start=1):
        heading = None if fenced else HEADING.match(raw)
        if heading and in_workflow is not None and len(heading.group(1)) <= workflow_level:
            in_workflow = None
        if in_workflow is not None:
            workflow_text[in_workflow] = workflow_text.get(in_workflow, "") + raw + "\n"
        if FENCE.match(raw) or fenced:
            if current is not None and last_field and block and raw.strip():
                current.fields[last_field] = f"{current.fields[last_field]} {raw.strip()}".strip()
            if FENCE.match(raw):
                fenced = not fenced
            continue
        if heading:
            level, title = len(heading.group(1)), heading.group(2)
            last_field = None
            if current and level <= current_level:
                current = None
            in_owner = False
            fr = FR_HEADING.match(title)
            workflow = WORKFLOW_HEADING.match(title)
            if fr:
                current, current_level = Fr(int(fr.group(1)) if fr.group(1).isdigit() else 0, number), level
                frs.append(current)
            elif workflow:
                workflows.add(int(workflow.group(1)))
                in_workflow, workflow_level = int(workflow.group(1)), level
            elif title.lower().rstrip(":") == "owner inputs":
                owner_section = in_owner = True
            continue
        if label := WORKFLOW_LABEL.match(raw):
            workflows.add(int(label.group(1)))
            in_workflow, workflow_level = int(label.group(1)), 7
            workflow_text[in_workflow] = workflow_text.get(in_workflow, "") + raw + "\n"
        if in_owner and (item := OWNER_ITEM.match(raw)):
            owner_items[int(item.group(1))] = item.group(2)
            continue
        if current is None:
            continue
        found = labels(raw)
        if found:
            for name, value in found:
                current.fields.setdefault(name, value)
                last_field = name
            block = not FIELD.match(raw)
        elif last_field and (block or raw[:1].isspace()) and raw.strip():
            current.fields[last_field] = f"{current.fields[last_field]} {raw.strip()}".strip()
        elif raw.strip():
            last_field = None
    return Doc(frs, workflows, workflow_text, owner_section, owner_items)


def labels(raw: str) -> list[tuple[str, str]]:
    segments = DOT.split(raw.strip()) if raw.strip() else []
    if not segments:
        return []
    found: list[tuple[str, str]] = []
    listed = FIELD.match(raw)
    if listed:
        name = (listed.group(1) or listed.group(2)).strip().lower()
        found.append((name, DOT.split(listed.group(3).strip())[0].strip()))
        segments = segments[1:]
    for index, segment in enumerate(segments):
        label = LABEL.match(segment)
        if not label:
            if index == 0 and not found:
                return []
            continue
        name = label.group(1).strip().lower()
        if not label.group(2) and name in INLINE:
            name = f"{name} plan"
        found.append((name, label.group(3).strip().lstrip(":").strip()))
    return found


def split_top(value: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(value):
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == "," and depth == 0:
            parts.append(value[start:index])
            start = index + 1
    parts.append(value[start:])
    return [part.strip() for part in parts if part.strip()]


def substrate_gaps(key: str, value: str) -> tuple[list[Gap], set[str]]:
    gaps: list[Gap] = []
    seen: set[str] = set()
    for item in split_top(value.rstrip(".")):
        word = re.split(r"[\s(:]", item, maxsplit=1)[0].strip("`").lower()
        if word not in SUBSTRATES:
            gaps.append(Gap(f"{key} substrate", f"'{item}' is not one of {', '.join(SUBSTRATES)}"))
            continue
        seen.add(word)
        if word != "cloud" and not re.search(r"\(.+\)", item):
            gaps.append(Gap(f"{key} substrate", f"{word} needs its reason in brackets: {word} (<why not the cloud>)"))
    return gaps, seen


def clause_repo(value: str, start: int) -> str | None:
    before = re.sub(r"`[^`]*`", "", value[:start])
    clause = re.split(r"[;,]", before)[-1]
    found = OTHER_REPO.search(clause)
    return found.group(1) if found else None


def eval_targets(value: str, place: Place) -> tuple[list[Path], list[str]]:
    found: list[Path] = []
    unchecked: list[str] = []
    spans = [(match.start(), match.group(1) or match.group(2)) for match in SPAN.finditer(value)]
    bare = SPAN.sub(lambda match: " " * len(match.group(0)), value)
    spans += [(match.start(), match.group(1)) for match in BARE.finditer(bare)]
    for start, span in spans:
        other = clause_repo(value, start)
        base, label = place.root, ""
        if other and other != place.repo:
            base, label = place.workspace / other, other
        github = GITHUB.match(span)
        if github:
            repo, path = github.group(1), github.group(2)
            root = place.root if repo == place.repo else place.workspace / repo
            if root.is_dir():
                found.append(root / path)
            else:
                unchecked.append(f"{repo}:{path}")
            continue
        for word in span.split():
            word = word.rstrip(".:;)").split("::", 1)[0]
            if (
                not word
                or URL.search(word)
                or word.startswith(("-", "~", "/", "$", "<"))
                or any(c in word for c in "=*{}<>|")
                or not PATHLIKE.search(word)
            ):
                continue
            if word.split("/", 1)[0] in SKIPPED_DIRS:
                continue
            if not base.is_dir():
                unchecked.append(f"{label}:{word}")
            elif "/" not in word:
                found.append(locate(base, word))
            elif CODE_FILE.search(word) or (base / word.split("/", 1)[0]).exists():
                found.append(base / word)
    return found, unchecked


def locate(root: Path, name: str) -> Path:
    for path in root.rglob(name):
        if not SKIPPED_DIRS.intersection(path.relative_to(root).parts):
            return path
    return root / name


def eval_gaps(key: str, name: str, value: str, done: bool, place: Place) -> tuple[list[Gap], list[str]]:
    code = name.replace(" ", "-")
    if NONE_YET.match(value):
        return ([Gap(f"{key} {code}", "done but none yet")] if done else []), []
    gaps: list[Gap] = []
    paths, unchecked = eval_targets(value, place)
    if not paths and not unchecked:
        gaps.append(Gap(f"{key} {code}", "names no file: give the eval's path, or `none yet`"))
    gaps += [
        Gap(f"{key} {code}-path", f"{path} does not exist (another repo's path needs djdk-inc/<repo> before it)")
        for path in paths
        if not path.exists()
    ]
    if name == "live eval" and not re.search(r"\bread-only\b|\bwrites\b", value, re.IGNORECASE):
        gaps.append(Gap(f"{key} live-eval", "say whether it is read-only or writes (and what)"))
    return gaps, [f"{key} {code}-path: unchecked, no checkout for {item}" for item in unchecked]


def lint(doc: Doc, place: Place) -> tuple[list[Gap], list[str]]:
    gaps: list[Gap] = []
    notes: list[str] = []
    needed: set[int] = set()
    numbers = [fr.number for fr in doc.frs if fr.number]
    for number in sorted({n for n in numbers if numbers.count(n) > 1}):
        gaps.append(Gap(f"FR{number} heading", "number used by more than one FR"))
    listed_shape = [fr for fr in doc.frs if not fr.workshop and not fr.fields.get("status", "").startswith("dropped")]
    if listed_shape and not doc.owner_section:
        gaps.append(Gap("doc owner-inputs", "no '## Owner inputs' section listing what only the owner can give"))
    for fr in doc.frs:
        key = fr.key
        values = fr.fields
        status = values.get("status", "")
        if status.startswith("dropped"):
            continue
        required = WORKSHOP_REQUIRED if fr.workshop else REQUIRED
        if fr.workshop and status.startswith(("workshopped", "building", "done")):
            required = required + WORKSHOP_DESIGN
        gaps += [Gap(f"{key} {name.replace(' ', '-')}", "missing") for name in required if not values.get(name)]
        if status and not STATUS.match(status):
            gaps.append(
                Gap(
                    f"{key} status",
                    f"'{status[:60]}' is not open, workshopped, building, done (<what is missing>) or dropped (<why>)",
                )
            )
        if status.startswith(("workshopped", "building")) and NONE_YET.match(values.get("eval", "")):
            gaps.append(Gap(f"{key} eval", f"{status.split()[0]} but none yet: the workshop writes the eval first"))
        dependencies = values.get("dependencies", "")
        if dependencies and not dependencies.lower().startswith("none") and not DEPENDENCY_MARK.search(dependencies):
            gaps.append(Gap(f"{key} dependencies", "mark each one ready, Claude sets it up, or you, once"))
        for item in (int(n) for n in OWNER_REF.findall(dependencies)):
            needed.add(item)
            if item not in doc.owner_items:
                gaps.append(Gap(f"{key} dependencies", f"owner input {item} is not under Owner inputs"))
        done = status.startswith("done")
        rounds = CLEAN_ROOM.search(status)
        if not done and rounds and int(rounds.group(1)) > ROUND_CAP:
            gaps.append(Gap(f"{key} clean-room", f"{rounds.group(1)} rounds, past the cap of {ROUND_CAP}: flag it"))
        workflow = values.get("workflow", "")
        if workflow:
            tagged = re.search(r"\bW(\d+)\b", workflow)
            if not tagged:
                gaps.append(Gap(f"{key} workflow", "names no W<n> workflow"))
            elif int(tagged.group(1)) not in doc.workflows:
                gaps.append(Gap(f"{key} workflow", f"W{tagged.group(1)} has no heading in this file"))
            elif not fr.tag.search(text := doc.workflow_text.get(int(tagged.group(1)), "")):
                if fr.number and re.search(r"\bFR-NNN\b", text):
                    notes.append(f"{key} workflow-node: W{tagged.group(1)} still tags a step FR-NNN; put {key} there")
                else:
                    gaps.append(Gap(f"{key} workflow-node", f"W{tagged.group(1)}'s diagram has no step tagged {key}"))
        seen: set[str] = set()
        if values.get("substrate"):
            found, seen = substrate_gaps(key, values["substrate"])
            gaps += found
        owner = values.get("owner inputs", "")
        if owner:
            bare = re.sub(r"\([^()]*\)", "", owner).strip()
            listed = NUMBERS.match(bare) if re.fullmatch(r"[\d,\s]+[.;]?", bare) else NUMBERS.match(owner)
            if owner.lower().startswith("none"):
                if "owner" in seen:
                    gaps.append(Gap(f"{key} owner-inputs", "substrate says owner but no owner input is listed"))
            elif not listed:
                gaps.append(Gap(f"{key} owner-inputs", "write none, or the numbers of items under Owner inputs"))
            else:
                for item in (int(n) for n in re.findall(r"\d+", listed.group(0))):
                    needed.add(item)
                    if item not in doc.owner_items:
                        gaps.append(Gap(f"{key} owner-inputs", f"item {item} is not under Owner inputs"))
        if done and not re.search(r"https?://", values.get("pr", "")):
            gaps.append(Gap(f"{key} pr", "done but no PR or commit URL"))
        for name in ("eval", "live eval"):
            if values.get(name):
                found_gaps, found_notes = eval_gaps(key, name, values[name], done, place)
                gaps += found_gaps
                notes += found_notes
    for item, text in sorted(doc.owner_items.items()):
        if item not in needed:
            gaps.append(Gap(f"owner{item} needed", "no FR lists it under Owner inputs"))
        if not re.search(r"\b(waiting|given)\b", text, re.IGNORECASE):
            gaps.append(Gap(f"owner{item} status", "say waiting or given"))
    return gaps, notes


def main_workspace(root: Path) -> Path:
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    common = Path(result.stdout.strip())
    return common.parent.parent if result.returncode == 0 and common.name == ".git" else root.parent


def git_root(start: Path) -> Path:
    result = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    return Path(result.stdout.strip()) if result.returncode == 0 else start


def repo_name(root: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), "remote", "get-url", "origin"], capture_output=True, text=True, check=False
    )
    url = result.stdout.strip()
    if result.returncode == 0 and url:
        return re.sub(r"\.git$", "", url.rstrip("/").rsplit("/", 1)[-1])
    return root.name


def known(root: Path) -> list[str]:
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        tool = cast(dict[str, object], data.get("tool", {}))
        table = cast(dict[str, object], tool.get("frlint", {}))
        return [str(entry) for entry in cast(list[object], table.get("known", []))]
    package = root / "package.json"
    if package.is_file():
        manifest = cast(dict[str, object], json.loads(package.read_text(encoding="utf-8")))
        table = cast(dict[str, object], manifest.get("frlint", {}))
        return [str(entry) for entry in cast(list[object], table.get("known", []))]
    return []


def check(path: Path, root: Path | None = None, workspace: Path | None = None, strict: bool = False) -> int:
    root = (root or git_root(path.resolve().parent)).resolve()
    place = Place(root, repo_name(root), (workspace or main_workspace(root)).resolve())
    doc = parse(path.read_text(encoding="utf-8"))
    gaps, notes = lint(doc, place)
    red, summary = report(path.name, gaps, notes, root, strict, {fr.number for fr in doc.frs})
    sys.stdout.write(f"frlint: {'FAIL' if red else 'PASS'} {path.name}, {len(doc.frs)} FR(s), {summary}\n")
    return 1 if red else 0


KNOWN_FR = re.compile(r"^FR(\d+)\b")


def report(name: str, gaps: list[Gap], notes: list[str], root: Path, strict: bool, owned: set[int]) -> tuple[bool, str]:
    """Judge the known list against this target's gaps. A repo with both PRODUCT.md and PRODUCT/ shares one known
    list, so an entry naming an FR this target does not hold belongs to the other target and is left to it."""
    accepted: set[str] = set() if strict else set(known(root))
    accepted = {entry for entry in accepted if not (fr := KNOWN_FR.match(entry)) or int(fr.group(1)) in owned}
    keys = {gap.key for gap in gaps}
    new = [gap for gap in gaps if gap.key not in accepted]
    old = [gap for gap in gaps if gap.key in accepted]
    unchecked = {note.split(":", 1)[0] for note in notes}
    stale = sorted(accepted - keys - unchecked)
    out = sys.stdout
    for gap in new:
        out.write(f"{name}: {gap.line()}\n")
    for gap in old:
        out.write(f"{name}: known: {gap.line()}\n")
    for entry in stale:
        out.write(
            f"{name}: {entry}: fixed, remove it from the frlint known list (pyproject.toml [tool.frlint] or package.json frlint)\n"
        )
    for note in notes:
        out.write(f"{name}: note: {note}\n")
    return bool(new or stale), f"{len(new)} gap(s), {len(old)} known, {len(stale)} stale"


def check_folder(path: Path, root: Path | None = None, strict: bool = False, write: bool = True) -> int:
    from frlint.folder import FR_DIR, index, lint_folder

    root = (root or git_root(path.resolve())).resolve()
    pages, gaps = lint_folder(path)
    owned = {int(found.group(1)) for item in path.iterdir() if item.is_dir() and (found := FR_DIR.match(item.name))}
    notes: list[str] = []
    readme = path / "README.md"
    wanted = index(pages)
    current = readme.read_text(encoding="utf-8") if readme.is_file() else None
    if current != wanted:
        if write:
            readme.write_text(wanted, encoding="utf-8")
            notes.append(f"README.md: rewrote the index ({len(pages)} FR(s))")
        else:
            gaps.append(Gap("doc index", "README.md is not the generated index: run frlint without --check"))
    red, summary = report(path.name, gaps, notes, root, strict, owned)
    sys.stdout.write(f"frlint: {'FAIL' if red else 'PASS'} {path.name}/, {len(pages)} FR(s), {summary}\n")
    return 1 if red else 0


def default_targets() -> list[Path]:
    root = git_root(Path.cwd())
    found = [path for path in (root / "PRODUCT.md", root / "PRODUCT") if path.exists()]
    return found or [root / "PRODUCT.md"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="frlint")
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--all", action="store_true", help="fail on known gaps too")
    parser.add_argument("--check", action="store_true", help="PRODUCT/ only: write nothing, fail on a stale index")
    args = parser.parse_args(argv)
    files = cast(Iterable[Path], args.files or default_targets())
    codes: list[int] = []
    for path in files:
        if path.is_dir():
            codes.append(check_folder(path, cast(Path | None, args.root), bool(args.all), not args.check))
            continue
        if not path.is_file():
            sys.stdout.write(f"frlint: FAIL {path}: no such file\n")
            codes.append(1)
            continue
        codes.append(check(path, cast(Path | None, args.root), cast(Path | None, args.workspace), bool(args.all)))
    return max(codes, default=0)


if __name__ == "__main__":
    raise SystemExit(main())
