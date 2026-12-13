import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None

PLACEHOLDER = re.compile(r"<(?:name|email|phone|address|code|card|secret)-\d+>")
NAMES_FILE = Path("~/.config/traces/names.txt")

SECRET_KEYS = re.compile(
    r"(?:^|_)(?:password|passwd|passcode|secret|token|api_?key|authorization|cookie|session|credential)s?$",
    re.IGNORECASE,
)
CODE_KEYS = re.compile(r"(?:^|_)(?:code|otp|pin|verification(?:_code)?|2fa|mfa)$", re.IGNORECASE)
NAME_KEYS = re.compile(
    r"(?:^|_)(?:first_?name|last_?name|full_?name|given_?name|family_?name|contact|recipient|sender|"
    r"customer|driver|courier|owner|guest|attendee|display_?name|user_?name|username)$",
    re.IGNORECASE,
)
NOT_NAME_KEYS = re.compile(r"(?:file|tab|sheet|product|item|store|app|step|command|tool|event|kind)_?name$", re.I)
ADDRESS_KEYS = re.compile(r"(?:^|_)(?:address|street|addr|address_?line\d?|postal_?code|zip(?:_?code)?)$", re.I)
EMAIL_KEYS = re.compile(r"(?:^|_)(?:email|e_?mail)(?:_?address)?$", re.IGNORECASE)
PHONE_KEYS = re.compile(r"(?:^|_)(?:phone|mobile|cell|tel|telephone)(?:_?number)?$", re.IGNORECASE)
PERSON_KEYS = (EMAIL_KEYS, PHONE_KEYS, ADDRESS_KEYS)

EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?![\w-])")
PHONE = re.compile(
    r"(?<![\w+])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?!\d)"
    r"|(?<![\w+])\+\d{8,15}(?!\d)"
)
STREET_TYPES = (
    r"St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Ct|Court|Pl|Place|Pkwy|Parkway|Hwy|"
    r"Highway|Ter|Terrace|Cir|Circle|Sq|Square|Loop|Trl|Trail"
)
ADDRESS = re.compile(
    rf"(?<![\w$.])\d{{1,6}}[A-Za-z]?(?:\s+(?:[NSEW]|NE|NW|SE|SW))?(?:\s+[A-Z0-9][\w'.-]*){{1,4}}\s+(?:{STREET_TYPES})\b"
    r"(?:\s+(?:[NSEW]|NE|NW|SE|SW)\b)?(?:,?\s*(?:#|Apt\.?|Unit|Suite|Ste\.?)\s*[\w-]+)?"
)
CODE = re.compile(
    r"(?i)(\b(?:code|otp|pin|passcode|verification|one[- ]time)\b[^\n\d]{0,24}?)"
    r"(?<![\d$.])(\d{4,8}|(?=[A-Z0-9]*\d)[A-Z0-9]{6,8})(?![\d.])"
)
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{12,}")
TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9_-]{20,}(?![\w-])")
SEGMENT = re.compile(r"[-_]")


def luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def secret_like(text: str) -> bool:
    return any(
        len(part) >= 20
        and any(c.isdigit() for c in part)
        and any(c.isalpha() for c in part)
        and not re.fullmatch(r"[0-9a-f]+", part)
        for part in SEGMENT.split(text)
    )


def configured_names() -> list[str]:
    names = [n.strip() for n in os.environ.get("TRACES_REDACT_NAMES", "").split(",")]
    path = Path(os.environ.get("TRACES_NAMES_FILE", str(NAMES_FILE))).expanduser()
    if path.is_file():
        names += [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    return sorted({n for n in names if len(n) >= 2}, key=len, reverse=True)


@dataclass
class Redactor:
    names: list[str] = field(default_factory=configured_names)
    seen: dict[tuple[str, str], str] = field(default_factory=lambda: {})
    counts: dict[str, int] = field(default_factory=lambda: {})
    known: dict[str, tuple[str, str]] = field(default_factory=lambda: {})

    def __post_init__(self) -> None:
        for name in self.names:
            self.remember("name", name)

    def placeholder(self, kind: str, value: str) -> str:
        key = (kind, value.strip().lower())
        if key not in self.seen:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.seen[key] = f"<{kind}-{self.counts[kind]}>"
        return self.seen[key]

    def remember(self, kind: str, value: str) -> tuple[str, str]:
        literal = value.strip()
        if kind != "name":
            if len(literal) >= 2:
                self.known.setdefault(literal.lower(), (kind, literal))
            return self.known.get(literal.lower(), (kind, literal))
        parts = [p for p in re.split(r"[\s,]+", literal) if len(p) >= 3 and p.isalpha()]
        owners = [self.known[k] for k in (literal.lower(), *(p.lower() for p in parts)) if k in self.known]
        owner = next((o for o in owners if o[0] == "name"), (kind, literal))
        for key in (literal.lower(), *(p.lower() for p in parts)):
            if len(key) >= 2:
                self.known[key] = owner
        return owner

    def learn(self, kind: str, value: str) -> str:
        if PLACEHOLDER.fullmatch(value.strip()):
            return value
        return self.placeholder(*self.remember(kind, value))

    def literals(self, text: str) -> str:
        if not self.known:
            return text
        pattern = "|".join(re.escape(k) for k in sorted(self.known, key=len, reverse=True))
        swap = re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.IGNORECASE)
        parts = re.split(f"({PLACEHOLDER.pattern})", text)
        return "".join(part if PLACEHOLDER.fullmatch(part) else swap.sub(self.swap, part) for part in parts)

    def swap(self, match: re.Match[str]) -> str:
        return self.placeholder(*self.known[match[0].lower()])

    def text(self, text: str) -> str:
        if not text:
            return text
        text = self.literals(text)
        text = BEARER.sub(lambda m: f"{m[1]} {self.placeholder('secret', m[0])}", text)
        text = EMAIL.sub(lambda m: self.placeholder("email", m[0]), text)
        text = CODE.sub(lambda m: m[1] + self.placeholder("code", m[2]), text)
        text = CARD.sub(self.card, text)
        text = PHONE.sub(lambda m: self.placeholder("phone", m[0]), text)
        text = ADDRESS.sub(lambda m: self.placeholder("address", m[0]), text)
        return TOKEN.sub(self.token, text)

    def token(self, match: re.Match[str]) -> str:
        return self.placeholder("secret", match[0]) if secret_like(match[0]) else match[0]

    def card(self, match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match[0])
        return self.placeholder("card", digits) if luhn(digits) else match[0]

    def keyed(self, key: str, value: Json) -> Json | None:
        if not isinstance(value, str | int) or isinstance(value, bool) or value == "":
            return None
        text = str(value)
        if PLACEHOLDER.fullmatch(text):
            return text
        rules: list[tuple[re.Pattern[str], str]] = [
            (SECRET_KEYS, "secret"),
            (CODE_KEYS, "code"),
            (EMAIL_KEYS, "email"),
            (PHONE_KEYS, "phone"),
            (ADDRESS_KEYS, "address"),
        ]
        for pattern, kind in rules:
            if pattern.search(key):
                return self.learn(kind, text)
        if NAME_KEYS.search(key) and not NOT_NAME_KEYS.search(key):
            return self.learn("name", text)
        return None

    def person(self, record: dict[str, Json]) -> None:
        name = record.get("name")
        if isinstance(name, str) and name and any(p.search(k) for k in record for p in PERSON_KEYS):
            self.learn("name", name)

    def value(self, value: Json, key: str = "") -> Json:
        if key and (replaced := self.keyed(key, value)) is not None:
            return replaced
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.value(item, key) for item in value]
        if isinstance(value, dict):
            self.person(value)
            for k, v in value.items():
                self.keyed(k, v)
            return {self.text(k): self.value(v, k) for k, v in value.items()}
        return value


def leaks(document: Json, planted: Iterable[str]) -> list[str]:
    flat = flatten(document)
    return [value for value in planted if value.lower() in flat.lower()]


def flatten(document: Json) -> str:
    parts: list[str] = []
    walk(document, parts.append)
    return "\n".join(parts)


def walk(document: Json, visit: Callable[[str], None]) -> None:
    if isinstance(document, dict):
        for key, item in document.items():
            visit(key)
            walk(item, visit)
    elif isinstance(document, list):
        for item in document:
            walk(item, visit)
    elif document is not None:
        visit(str(document))
