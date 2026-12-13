from dataclasses import dataclass


@dataclass(frozen=True)
class EvalCase:
    id: str
    input: str
    expected: str


CASES: list[EvalCase] = [
    EvalCase(id="name-001", input="project_name", expected="template-py"),
    EvalCase(id="traces-001", input="traces", expected="PASS=1 FAIL=0"),
]
