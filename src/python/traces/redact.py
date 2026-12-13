import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None

KINDS = ("name", "email", "phone", "address", "code", "card", "secret")
PLACEHOLDER = re.compile(rf"<(?:{'|'.join(KINDS)})-\d+>")
NAMES_FILE = Path("~/.config/traces/names.txt")
REPLAY_BASE = 1000

SECRET_KEYS = re.compile(
    r"(?:^|_)(?:password|passwd|passcode|secret|token|api_?key|authorization|auth|cookie|session|credential|"
    r"private_?key|client_?secret)s?$"
)
CODE_KEYS = re.compile(r"(?:^|_)(?:code|otp|pin|verification(?:_code)?|2fa|mfa|security_?code)$")
PEOPLE = (
    r"contact|recipient|sender|customer|client|driver|courier|owner|guest|attendee|passenger|traveler|traveller|"
    r"patient|member|buyer|seller|payee|payer|organizer|organiser|requester|assignee|reviewer|author|person|"
    r"user|account_?holder|cardholder|beneficiary|employee|manager|friend|spouse|partner|parent|child"
)
NAME_KEYS = re.compile(
    rf"(?:^|_)(?:(?:{PEOPLE})(?:_?(?:name|full_?name|first_?name|last_?name))?|"
    r"(?:first|last|full|given|family|middle|maiden|nick|display|legal|preferred|sur)_?name|username|"
    r"attn|signed_?by|name_?on_?card)$"
)
NOT_NAME_KEYS = re.compile(r"(?:file|tab|sheet|product|item|store|app|step|command|tool|event|kind|host)_?name$")
ADDRESS_KEYS = re.compile(
    r"(?:^|_)(?:address|street|addr|address_?line\d?|postal_?code|post_?code|zip(?:_?code)?|ship_?to|"
    r"bill_?to|delivery_?address)$"
)
EMAIL_KEYS = re.compile(r"(?:^|_)(?:email|e_?mail)(?:_?address)?$")
PHONE_KEYS = re.compile(r"(?:^|_)(?:phone|mobile|cell|tel|telephone|sms|whatsapp)(?:_?number)?$")
PERSON_KEYS = (EMAIL_KEYS, PHONE_KEYS, ADDRESS_KEYS)
MESSAGE_KEYS = {"subject", "body", "message", "text", "html"}

EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?![\w-])")
PHONE = re.compile(
    r"(?<![\w+$.:/])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?!\d)"
    r"|(?<![\w+$.:/-])(?:\+?1)?[2-9]\d{2}[2-9]\d{6}(?!\w)"
    r"|(?<![\w+])\+\d{1,3}(?:[\s.-]?\(?\d{1,5}\)?){1,5}(?!\w)"
)
STREET_TYPES = (
    r"St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Ct|Court|Pl|Place|Pkwy|Parkway|Hwy|"
    r"Highway|Ter|Terrace|Cir|Circle|Sq|Square|Loop|Trl|Trail|Crescent|Cres|Close|Row|Alley|Mews"
)
UNIT = r"(?:,?\s*(?:#|Apt\.?|Apartment|Unit|Suite|Ste\.?|Fl\.?|Floor)\s*[\w-]+)?"
CITY_TAIL = r"(?:,\s*[A-Z][A-Za-z .'-]{1,30},\s*[A-Z]{2}(?:\s+\d{5}(?:-\d{4})?)?|,?\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?)?"
UNIT_WORDS = r"(?:Apt|Apartment|Unit|Suite|Ste|Fl|Floor|N|S|E|W|NE|NW|SE|SW)\b"
ADDRESS = re.compile(
    rf"(?<![\w$.])\d{{1,6}}[A-Za-z]?(?:\s+(?:[NSEW]|NE|NW|SE|SW))?(?:\s+[A-Z0-9][\w'.-]*){{1,4}}\s+(?:{STREET_TYPES})\b"
    rf"(?:\s+(?:[NSEW]|NE|NW|SE|SW)\b)?{UNIT}{CITY_TAIL}(?!\s+(?!{UNIT_WORDS})[A-Z][a-z])"
)
LOWER_ADDRESS = re.compile(
    r"(?<![\w$.])\d{2,6}(?:\s+[a-z][\w'-]*){1,3}\s+(?:street|avenue|road|boulevard|drive|lane|court|place|"
    r"parkway|terrace|crescent)\b" + UNIT,
)
CODE = re.compile(
    r"(?i)(\b(?:code|otp|pin|passcode|verification|one[- ]time)\b[^\n\d]{0,24}?)"
    r"(?<![\d$.])(\d{4,8}|(?=[A-Z0-9]*\d)[A-Z0-9]{6,8})(?!\d|\.\d|[A-Za-z])"
)
CODE_FIRST = re.compile(
    r"(?i)(?<![\d$.])(\d{4,8})(?!\d|\.\d)(?=\s+(?:is|=|:)\s+(?:your|the)?\s*[\w -]{0,20}?"
    r"\b(?:code|otp|pin|passcode)\b)"
)
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{12,}")
KNOWN_TOKENS = re.compile(
    r"(?<![\w-])(?:xox[abprsoe]-[A-Za-z0-9-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})"
)
AWS_SECRET = re.compile(r"(?<![\w/+=])(?=[A-Za-z0-9/+]*[/+])[A-Za-z0-9/+]{40}(?![\w/+=])")
TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9_-]{20,}(?![\w-])")
SEGMENT = re.compile(r"[-_]")
APOSTROPHES = "'\u2019-"
NAME_PART = re.compile(rf"[^\W\d_]+(?:[{APOSTROPHES}][^\W\d_]+)*")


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


def snake(key: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key.strip())
    return re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")


def configured_names() -> list[str]:
    names = [n.strip() for n in os.environ.get("TRACES_REDACT_NAMES", "").split(",")]
    path = Path(os.environ.get("TRACES_NAMES_FILE", str(NAMES_FILE))).expanduser()
    if path.is_file():
        names += [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    return sorted({n for n in names if len(n) >= 2}, key=len, reverse=True)


def name_parts(literal: str) -> list[str]:
    found: list[str] = []
    for word in NAME_PART.findall(literal):
        found.append(word)
        found += [piece for piece in re.split(f"[{APOSTROPHES}]", word) if piece != word]
    return [part for part in found if len(part) >= 2]


@dataclass
class Redactor:
    names: list[str] = field(default_factory=configured_names)
    base: int = 0
    seen: dict[tuple[str, str], str] = field(default_factory=lambda: {})
    counts: dict[str, int] = field(default_factory=lambda: {})
    known: dict[str, tuple[str, str]] = field(default_factory=lambda: {})
    exact: dict[str, tuple[str, str]] = field(default_factory=lambda: {})

    def __post_init__(self) -> None:
        for name in self.names:
            self.remember("name", name)

    def placeholder(self, kind: str, value: str) -> str:
        key = (kind, value.strip().lower())
        if key not in self.seen:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.seen[key] = f"<{kind}-{self.base + self.counts[kind]}>"
        return self.seen[key]

    def owner_of(self, literal: str) -> tuple[str, str] | None:
        return self.exact.get(literal) or self.known.get(literal.lower())

    def bind(self, literal: str, owner: tuple[str, str]) -> None:
        if len(literal) <= 3:
            self.exact[literal] = owner
        else:
            self.known[literal.lower()] = owner

    def remember(self, kind: str, value: str) -> tuple[str, str]:
        literal = value.strip()
        if kind != "name":
            owner = self.owner_of(literal) or (kind, literal)
            if (len(literal) >= 2 and not literal.isdigit()) or len(literal) >= 4:
                self.bind(literal, owner)
            return owner
        parts = name_parts(literal)
        owners = [o for o in (self.owner_of(k) for k in (literal, *parts)) if o is not None and o[0] == "name"]
        owner = owners[0] if owners else (kind, literal)
        for key in (literal, *parts):
            if len(key) >= 2:
                self.bind(key, owner)
        return owner

    def learn(self, kind: str, value: str) -> str:
        if PLACEHOLDER.fullmatch(value.strip()):
            return value
        return self.placeholder(*self.remember(kind, value))

    def literals(self, text: str) -> str:
        if not self.known and not self.exact:
            return text
        before = r"(?<![\w$.:-])"
        after = r"(?![\w:]|[.,]\d|-\w)"
        swaps: list[re.Pattern[str]] = []
        if self.known:
            words = "|".join(re.escape(k) for k in sorted(self.known, key=len, reverse=True))
            swaps.append(re.compile(rf"{before}(?:{words}){after}", re.IGNORECASE))
        if self.exact:
            words = "|".join(re.escape(k) for k in sorted(self.exact, key=len, reverse=True))
            swaps.append(re.compile(rf"{before}(?:{words}){after}"))
        out: list[str] = []
        for part in re.split(f"({PLACEHOLDER.pattern})", text):
            if not PLACEHOLDER.fullmatch(part):
                for swap in swaps:
                    part = swap.sub(self.swap, part)
            out.append(part)
        return "".join(out)

    def swap(self, match: re.Match[str]) -> str:
        owner = self.owner_of(match[0])
        return self.placeholder(*owner) if owner else match[0]

    def text(self, text: str) -> str:
        if not text:
            return text
        text = self.literals(text)
        text = BEARER.sub(lambda m: f"{m[1]} {self.placeholder('secret', m[0])}", text)
        text = KNOWN_TOKENS.sub(lambda m: self.placeholder("secret", m[0]), text)
        text = AWS_SECRET.sub(self.aws, text)
        text = EMAIL.sub(lambda m: self.learn("email", m[0]), text)
        text = CODE.sub(lambda m: m[1] + self.learn("code", m[2]), text)
        text = CODE_FIRST.sub(lambda m: self.learn("code", m[1]), text)
        text = CARD.sub(self.card, text)
        text = ADDRESS.sub(lambda m: self.learn("address", m[0]), text)
        text = LOWER_ADDRESS.sub(lambda m: self.learn("address", m[0]), text)
        text = PHONE.sub(self.phone, text)
        return TOKEN.sub(self.token, text)

    def aws(self, match: re.Match[str]) -> str:
        value = match[0]
        mixed = any(c.isupper() for c in value) and any(c.islower() for c in value)
        return self.placeholder("secret", value) if mixed and not value.startswith("/") else value

    def phone(self, match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match[0])
        return self.learn("phone", match[0]) if 10 <= len(digits) <= 15 else match[0]

    def token(self, match: re.Match[str]) -> str:
        return self.placeholder("secret", match[0]) if secret_like(match[0]) else match[0]

    def card(self, match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match[0])
        return self.learn("card", digits) if luhn(digits) else match[0]

    def keyed(self, key: str, value: Json) -> Json | None:
        if not isinstance(value, str | int) or isinstance(value, bool) or value == "":
            return None
        text = str(value)
        if PLACEHOLDER.fullmatch(text):
            return text
        name = snake(key)
        rules: list[tuple[re.Pattern[str], str]] = [
            (SECRET_KEYS, "secret"),
            (CODE_KEYS, "code"),
            (EMAIL_KEYS, "email"),
            (PHONE_KEYS, "phone"),
            (ADDRESS_KEYS, "address"),
        ]
        for pattern, kind in rules:
            if pattern.search(name):
                return self.learn(kind, text)
        if NAME_KEYS.search(name) and not NOT_NAME_KEYS.search(name) and re.search(r"[^\W\d_]", text):
            return self.learn("email" if EMAIL.fullmatch(text.strip()) else "name", text)
        return None

    def person(self, record: dict[str, Json]) -> None:
        keys = {snake(k): v for k, v in record.items()}
        name = keys.get("name")
        if isinstance(name, str) and name and any(p.search(k) for k in keys for p in PERSON_KEYS):
            self.learn("name", name)
        if MESSAGE_KEYS & set(keys):
            for key in ("to", "cc", "bcc", "from", "reply_to"):
                for who in self.addressees(keys.get(key)):
                    self.learn("email" if EMAIL.fullmatch(who) else "name", who)

    def addressees(self, value: Json) -> list[str]:
        items = value if isinstance(value, list) else [value]
        return [i.strip() for i in items if isinstance(i, str) and i.strip() and not PLACEHOLDER.fullmatch(i.strip())]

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
