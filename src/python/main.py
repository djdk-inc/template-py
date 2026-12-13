import sys

from traces import Recorder, run


def project_name() -> str:
    return "template-py"


def hello(rec: Recorder) -> str:
    return rec.read("project", "name", project_name)


def main() -> None:
    outcome, _ = run("main", hello, frs=["FR-6"])
    sys.stdout.write(f"{outcome.result}\n")


if __name__ == "__main__":
    main()
