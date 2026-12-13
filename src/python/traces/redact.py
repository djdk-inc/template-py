import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None
type Owner = tuple[str, str]

KINDS = ("name", "email", "phone", "address", "code", "card", "secret", "id")
PLACEHOLDER = re.compile(rf"<(?:{'|'.join(KINDS)})-\d+>")
NAMES_FILE = Path("~/.config/traces/names.txt")
SHORT_NUMBER_KINDS = {"code", "card", "id", "address", "secret"}
WORD = re.compile(r"[^\W_]+")
CAPITAL_RUN = re.compile(r"\b[A-Z][a-z]+(?:[ \t]+[A-Z][a-z'\u2019]+){1,2}\b")
LEFTOVER = re.compile(r"[^\W_]{4,}")
MAX_DEPTH = 200
REPLAY_BASE = 1000
NOT_SECRET_WORDS = {"none", "null", "true", "false", "bearer", "basic", "token", "redacted", "unset", "empty"}

SECRET_KEYS = re.compile(
    r"(?:^|_)(?:password|passwd|pwd|passphrase|passcode|secret|token|api_?key|authorization|auth|cookie|session|"
    r"credential|(?:private|signing|stripe|access|secret|encryption|client|master|license)_?key|client_?secret)s?$"
)
CODE_KEYS = re.compile(r"(?:^|_)(?:code|otp|pin|verification(?:_code)?|2fa|mfa|security_?code|cvv|cvc|csc|cvv2)$")
NOT_CODE_KEYS = re.compile(
    r"(?:status|error|response|http|exit|return|reason|result|country|currency|language|lang|locale|region|state|"
    r"product|item|sku|promo|coupon|discount|color|colour|font|area|dial|iata|icao|airport|airline|station|"
    r"store|branch|tax|unit|zip|postal|post)_?code$"
)
CARD_KEYS = re.compile(
    r"(?:^|_)(?:card_?number|card_?no|pan|expiry|expiration|(?:card_?)?exp_?date|exp_?month|exp_?year|card_?exp)$"
)
ID_KEYS = re.compile(
    r"(?:^|_)(?:ssn|sin|social_?security(?:_?number)?|passport(?:_?number|_?no)?|national_?id|tax_?id|tin|"
    r"drivers?_?licen[cs]e(?:_?(?:number|no))?|dl_?number|licen[cs]e_?number|dob|date_?of_?birth|birth_?date|birthday)$"
)
PEOPLE = (
    r"contact|recipient|sender|customer|client|driver|courier|owner|guest|attendee|passenger|traveler|traveller|"
    r"patient|member|buyer|seller|payee|payer|organizer|organiser|requester|assignee|reviewer|author|person|"
    r"user|account_?holder|cardholder|beneficiary|employee|manager|friend|spouse|partner|parent|child|doctor|"
    r"dentist|nurse|rider|agent|tenant|landlord|student|teacher|coach|caller|invitee|participant|signer|"
    r"children|kids?|people|persons|family|household|"
    r"ship_?to|bill_?to|deliver_?to|addressee|emergency_?contact|next_?of_?kin|who"
)
NAME_KEYS = re.compile(
    rf"(?:^|_)(?:(?:{PEOPLE})s?(?:_?(?:name|names|full_?name|first_?name|last_?name))?|"
    r"(?:first|last|full|given|family|middle|maiden|nick|display|legal|preferred|real|sur)_?name|names|username|"
    r"attn|signed_?by|name_?on_?card)$"
)
LOGIN_KEYS = re.compile(r"(?:^|_)(?:username|user_?name|login|handle|nick_?name|display_?name)$")
NOT_NAME_KEYS = re.compile(
    r"(?:file|tab|sheet|product|item|store|app|step|command|tool|event|kind|host|package|model|branch|repo|"
    r"bucket|table|column|field|queue|topic|channel|project|service|domain|device)_?names?$"
)
ADDRESS_KEYS = re.compile(
    r"(?:^|_)(?:address|street|addr|address_?line\d?|postal_?code|post_?code|zip(?:_?code)?|ship_?to|"
    r"bill_?to|delivery_?address|home_?address|mailing_?address)$"
)
EMAIL_KEYS = re.compile(r"(?:^|_)(?:email|e_?mail|emails)(?:_?address)?$")
PHONE_KEYS = re.compile(r"(?:^|_)(?:phone|mobile|cell_?phone|tel|telephone|sms|whatsapp|fax)(?:_?number)?s?$")
PERSON_KEYS = (EMAIL_KEYS, PHONE_KEYS, ADDRESS_KEYS)
MESSAGE_KEYS = {"subject", "body", "message", "text", "html"}
BUSINESS_NAME = re.compile(
    r"(?:\w['\u2019]s\b|\b(?:Inc|LLC|Ltd|Co|Corp|Market|Store|Shop|Cafe|Restaurant|Bakery|Grocery|Pharmacy|"
    r"Bank|Hotel|Foods|Supermarket|Deli|Bar|Grill|Kitchen|Salon|Clinic|Hospital)\b)"
)
PART_KEYS = {"first", "last", "given", "family", "surname", "middle"}
BUSINESS_KEYS = {"hours", "website", "url", "category", "store_id", "place_id", "rating", "menu", "price_level"}

EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+(?:@|%40)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?![\w-])")
DISPLAY_NAME = re.compile(
    rf"(?<![\w<])([A-Z][\w{chr(39)}\u2019.-]*(?:[ \t]+[A-Z][\w{chr(39)}\u2019.-]*){{0,3}})"
    rf"[ \t]*<[ \t]*{EMAIL.pattern}[ \t]*>"
)
PHONE = re.compile(
    r"(?<![\w+$.])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s./-])\d{3}[\s.-]\d{4}(?!\d)"
    r"|(?<![\w+$.-])(?:\+?1)?[2-9]\d{2}[2-9]\d{6}(?!\w)"
    r"|(?<![\w+])\+\d{1,3}(?:[\s.-]?\(?\d{1,5}\)?){1,5}(?!\w)"
    r"|(?<![\w+.])(?<!\d )(?:00\d{1,3}[\s.-]?|0)\d{2,4}[\s.-]\d{3,4}[\s.-]\d{3,4}(?!\w|[\s.-]\d)"
    r"|(?<![\w+.])(?<!\d )07\d{3}[\s.-]?\d{6}(?!\w|[\s.-]\d)"
)
SURE_TYPES = (
    r"St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Drive|Ln|Lane|Ct|Pkwy|Parkway|Hwy|Highway|Ter|Terrace|Cres|"
    r"Crescent|Alley"
)
UNSURE_TYPES = r"Dr|Way|Court|Pl|Place|Cir|Circle|Sq|Square|Loop|Trl|Trail|Close|Row|Mews"
UNIT = r"(?:,?\s*(?:#|Apt\.?|Apartment|Unit|Suite|Ste\.?|Fl\.?|Floor)\s*[\w-]+)?"
CITY_TAIL = (
    r"(?:,?\s+[A-Z][A-Za-z.'-]+(?:\s[A-Z][A-Za-z.'-]+){0,2},?\s+[A-Z]{2}(?:\s+\d{5}(?:-\d{4})?)?(?![\w])"
    r"|,\s*[A-Z][A-Za-z .'-]{1,30}(?:,\s*[A-Z]{2}(?:\s+\d{5}(?:-\d{4})?)?)?|,?\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?)?"
)
STATE_TAIL = r",?\s+[A-Z][A-Za-z.'-]+(?:[ \t][A-Z][A-Za-z.'-]+){0,2},?[ \t]+[A-Z]{2}(?:[ \t]+\d{5}(?:-\d{4})?)?(?!\w)"
UNIT_WORDS = r"(?:Apt|Apartment|Unit|Suite|Ste|Fl|Floor|N|S|E|W|NE|NW|SE|SW)\b"
STREET_START = r"(?<![\w$.])\d{1,6}[A-Za-z]?(?:\s+(?:[NSEW]|NE|NW|SE|SW))?(?:\s+[A-Z0-9][\w'.-]*){1,4}\s+"
DIRECTION = r"(?:\s+(?:[NSEW]|NE|NW|SE|SW)\b)?"
ADDRESS = re.compile(
    rf"{STREET_START}(?:{SURE_TYPES})\b\.?(?<!\.){DIRECTION}{UNIT}{CITY_TAIL}"
    rf"|(?<![\w$.])\d{{2,6}}[A-Za-z]?(?:\s+[A-Z0-9][\w'.-]*){{1,4}}\s+(?:{UNSURE_TYPES})\b{DIRECTION}{UNIT}"
    rf"(?:{STATE_TAIL}|(?!\s+(?!{UNIT_WORDS})[A-Z][a-z]))"
)
NO_TYPE_ADDRESS = re.compile(
    r"(?<![\w$.])\d{1,6}(?:\s+[A-Za-z0-9.'-]+){1,4},\s*[A-Z][A-Za-z .'-]{1,30},\s*[A-Z]{2}\s+\d{5}(?:-\d{4})?"
)
LOWER_ADDRESS = re.compile(
    r"(?<![\w$.])\d{2,6}(?:\s+[a-z][\w'-]*){1,3}\s+(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|lane|ln|"
    r"court|ct|place|pl|parkway|pkwy|terrace|crescent|way|dr|cir|circle|trl|trail|hwy|highway)\b\.?"
    r"(?:,?\s*(?:#|apt\.?|unit|suite|ste\.?)\s*[\w-]+)?(?:,?\s+[a-z]+(?:\s[a-z]+)?,?\s+[a-z]{2}(?:\s+\d{5})?(?!\w))?"
)
PO_BOX = re.compile(r"(?i)\bP\.?\s?O\.?\s+Box\s+\d+")
CODE_WORDS = r"code|otp|pin|passcode|verification|one[- ]time|security code"
NOT_CODE_WORDS = r"(?:promo|coupon|discount|error|status|zip|area|country|currency|product|item|exit|http|tax|postal)"
CODE_VALUE = r"(?:\d{3}[- ]\d{3}|(?:\d ){3,7}\d|\d{2}(?: \d{2}){2,3}(?!\d)|\d{4,8}|(?=[A-Z0-9]*\d)[A-Z0-9]{6,8})"
CODE = re.compile(rf"(?i)(\b(?:{CODE_WORDS})\b[^\n\d]{{0,40}}?)(?<![\d$.])({CODE_VALUE})(?!\d|\.\d|[A-Za-z])")
CODE_FIRST = re.compile(
    rf"(?i)(?<![\d$.])(\d{{3}}[- ]\d{{3}}|\d{{4,8}})(?!\d|\.\d)"
    rf"(?=\s+(?:is|=|:|as)\s+[^\n]{{0,48}}?\b(?:{CODE_WORDS})\b)"
)
NOT_CODE_BEFORE = re.compile(rf"(?i)\b{NOT_CODE_WORDS}\s+$")
CODE_ENTER = re.compile(
    r"(?i)(\b(?:enter|use|type|input)\s+)(\d{4,8})\b(?=[^\n]{0,40}\b(?:verify|confirm|code|pin|sign|log|access))"
)
PASSWORD_TEXT = re.compile(
    r"(?i)(\b(?:password|passwd|pwd|passphrase|pin)(?:\s*[:=]\s*|\s+is\s+))(?!is\b|was\b|not\b)([^\s,;]+)"
)
SSN = re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])")
CARD = re.compile(
    r"(?<!\d)(?:3[47]\d{2}[ -]?\d{6}[ -]?\d{5}|[2-6]\d{3}(?:[ -]?\d{4}){2}[ -]?\d{1,4}(?:[ -]?\d{3})?)(?!\d)"
)
BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+([A-Za-z0-9._~+/=-]{12,})")
KNOWN_TOKENS = re.compile(
    r"(?<![\w-])(?:xox[abprsoe]-[A-Za-z0-9-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"glpat-[A-Za-z0-9_-]{16,}|(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{10,}|whsec_[A-Za-z0-9]{16,}|"
    r"sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|"
    r"shp(?:at|ss|ca|pa)_[A-Fa-f0-9]{24,}|https://hooks\.slack\.com/services/[A-Za-z0-9/_-]{16,}|"
    r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})"
)
AWS_SECRET = re.compile(r"(?<![\w/+=])(?=[A-Za-z0-9/+]*[/+])[A-Za-z0-9/+]{40}(?![\w/+=])")
TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9_-]{20,}(?![\w-])")
SEGMENT = re.compile(r"[-_]")
APOSTROPHES = "'" + chr(0x2019) + "-"
NAME_PART = re.compile(rf"[^\W\d_]+(?:[{APOSTROPHES}][^\W\d_]+)*")
CAPITAL = re.compile(r"(?<![^\W\d_])[A-ZÀ-Þ]")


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
        if not CAPITAL.match(word):
            continue
        found.append(word)
        found += [piece for piece in re.split(f"[{APOSTROPHES}]", word) if piece != word and CAPITAL.match(piece)]
    return [part for part in found if len(part) >= 2]


def shaped(kind: str, text: str, name: str) -> bool:
    digits = sum(c.isdigit() for c in text)
    if kind == "email":
        return "@" in text
    if kind == "phone":
        return digits >= 7
    if kind == "code":
        return digits >= 3 and 3 <= len(text) <= 12
    if kind == "card":
        return digits >= 2
    if kind == "address":
        return len(text) >= 5 and (digits > 0 or " " in text.strip())
    if kind == "secret":
        return len(text) >= 4 and text.strip().lower() not in NOT_SECRET_WORDS
    if kind == "id":
        return digits >= 4 or (digits >= 1 and len(text.strip()) >= 6 and not re.search(r"\s", text.strip()))
    return bool(re.search(r"[^\W\d_]", text)) and (bool(LOGIN_KEYS.search(name)) or bool(CAPITAL.search(text)))


@dataclass
class Redactor:
    names: list[str] = field(default_factory=configured_names)
    base: int = 0
    seen: dict[tuple[str, str], str] = field(default_factory=lambda: {})
    counts: dict[str, int] = field(default_factory=lambda: {})
    exact: dict[str, Owner] = field(default_factory=lambda: {})
    loose: dict[str, Owner] = field(default_factory=lambda: {})
    numbers: dict[str, Owner] = field(default_factory=lambda: {})
    first: dict[str, set[tuple[int, str]]] = field(default_factory=lambda: {})
    compiled: dict[tuple[tuple[int, str], ...], list[re.Pattern[str]]] = field(default_factory=lambda: {})

    def __post_init__(self) -> None:
        for name in self.names:
            self.learn("name", name)

    def placeholder(self, kind: str, value: str) -> str:
        key = (kind, value.strip().lower())
        if key not in self.seen:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.seen[key] = f"<{kind}-{self.base + self.counts[kind]}>"
        return self.seen[key]

    def owner_of(self, literal: str) -> Owner | None:
        return self.exact.get(literal) or self.loose.get(literal.lower()) or self.numbers.get(literal)

    def bind(self, literal: str, owner: Owner) -> None:
        if literal.isdigit():
            short_ok = owner[0] in SHORT_NUMBER_KINDS and len(literal) >= 3
            if (len(literal) >= 6 or short_ok) and literal not in self.numbers:
                self.numbers[literal] = owner
                self.index(literal, 2)
        elif owner[0] == "name" or len(literal) <= 3:
            for variant in {literal, literal.title(), literal.upper()}:
                if variant not in self.exact:
                    self.exact[variant] = owner
                    self.index(variant, 0)
        elif literal.lower() not in self.loose:
            self.loose[literal.lower()] = owner
            self.index(literal.lower(), 1)

    def remember(self, kind: str, value: str) -> Owner:
        literal = value.strip()
        owner = self.owner_of(literal) or (kind, literal)
        if len(literal) >= 2:
            self.bind(literal, owner)
        return owner

    def learn(self, kind: str, value: str) -> str:
        if PLACEHOLDER.fullmatch(value.strip()):
            return value
        if kind == "name":
            parts = name_parts(PLACEHOLDER.sub(" ", value))
            if parts:
                for part in parts:
                    owner = self.owner_of(part)
                    self.bind(part, owner if owner is not None else ("name", part))
                return self.literals(value)
            if PLACEHOLDER.search(value):
                return value
        return self.placeholder(*self.remember(kind, value))

    def index(self, literal: str, table: int) -> None:
        words = WORD.findall(literal)
        if words:
            self.first.setdefault(words[0].lower(), set()).add((table, literal))

    def patterns(self, text: str) -> list[re.Pattern[str]]:
        found: set[tuple[int, str]] = set()
        for word in {w.lower() for w in WORD.findall(text)}:
            found |= self.first.get(word, set())
        if not found:
            return []
        key = tuple(sorted(found))
        if key in self.compiled:
            return self.compiled[key]
        letter_before, letter_after = r"(?<![^\W_])", r"(?![^\W_])"
        made: list[re.Pattern[str]] = []
        for table, flags, before, after in (
            (0, 0, letter_before, letter_after),
            (1, re.IGNORECASE, letter_before, letter_after),
            (2, 0, r"(?<![\d$.])(?<!\d-)", r"(?!\d|[.,]\d|-\d)"),
        ):
            words = [literal for t, literal in key if t == table]
            if words:
                joined = "|".join(re.escape(k) for k in sorted(words, key=len, reverse=True))
                made.append(re.compile(rf"{before}(?:{joined}){after}", flags))
        if len(self.compiled) > 4096:
            self.compiled.clear()
        self.compiled[key] = made
        return made

    def literals(self, text: str) -> str:
        if not self.first:
            return text
        out: list[str] = []
        for part in re.split(f"({PLACEHOLDER.pattern}|{EMAIL.pattern})", text):
            if EMAIL.fullmatch(part):
                owner = self.owner_of(part)
                part = self.placeholder(*owner) if owner else part
            elif not PLACEHOLDER.fullmatch(part):
                for swap in self.patterns(part):
                    part = swap.sub(self.swap, part)
            out.append(part)
        return "".join(out)

    def label(self, text: str) -> str:
        spaced = re.sub(r"[-_]+", " ", text)
        done = self.text(spaced)
        out = done if done != spaced else self.text(text)
        for match in CAPITAL_RUN.finditer(out):
            self.learn("name", match[0])
        out = self.literals(out)
        parts = re.split(f"({PLACEHOLDER.pattern})", out)
        return "".join(part if PLACEHOLDER.fullmatch(part) else WORD.sub(self.any_case_name, part) for part in parts)

    def any_case_name(self, match: re.Match[str]) -> str:
        owner = self.exact.get(match[0].title()) if len(match[0]) >= 4 else None
        return self.placeholder(*owner) if owner and owner[0] == "name" else match[0]

    def swap(self, match: re.Match[str]) -> str:
        owner = self.owner_of(match[0])
        return self.placeholder(*owner) if owner else match[0]

    def text(self, text: str) -> str:
        if not text:
            return text
        for match in DISPLAY_NAME.finditer(text):
            self.learn("name", match[1])
        text = self.literals(text)
        text = self.sub(BEARER, lambda m: f"{m[1]} {self.learn('secret', m[2])}", text)
        text = self.sub(KNOWN_TOKENS, lambda m: self.learn("secret", m[0]), text)
        text = self.sub(AWS_SECRET, self.aws, text)
        text = self.sub(PASSWORD_TEXT, lambda m: m[1] + self.learn("secret", m[2]), text)
        text = self.sub(EMAIL, lambda m: self.learn("email", m[0]), text)
        text = self.sub(CODE, self.code, text)
        text = self.sub(CODE_FIRST, lambda m: self.learn("code", m[1]), text)
        text = self.sub(CODE_ENTER, lambda m: m[1] + self.learn("code", m[2]), text)
        text = self.sub(SSN, lambda m: self.learn("id", m[0]), text)
        text = self.sub(CARD, self.card, text)
        text = self.sub(PO_BOX, lambda m: self.learn("address", m[0]), text)
        text = self.sub(ADDRESS, lambda m: self.learn("address", m[0]), text)
        text = self.sub(NO_TYPE_ADDRESS, lambda m: self.learn("address", m[0]), text)
        text = self.sub(LOWER_ADDRESS, lambda m: self.learn("address", m[0]), text)
        text = self.sub(PHONE, self.phone, text)
        text = self.sub(TOKEN, self.token, text)
        return text

    def sub(self, pattern: re.Pattern[str], fill: Callable[[re.Match[str]], str], text: str) -> str:
        taken = [m.span() for m in PLACEHOLDER.finditer(text)]
        if not taken:
            return pattern.sub(fill, text)

        def guarded(match: re.Match[str]) -> str:
            start, end = match.span()
            if any(a < end and start < b for a, b in taken):
                return match[0]
            return fill(match)

        return pattern.sub(guarded, text)

    def code(self, match: re.Match[str]) -> str:
        if NOT_CODE_BEFORE.search(match.string[max(0, match.start() - 16) : match.start()]):
            return match[0]
        return match[1] + self.learn("code", match[2])

    def aws(self, match: re.Match[str]) -> str:
        value = match[0]
        mixed = any(c.isupper() for c in value) and any(c.islower() for c in value)
        return self.learn("secret", value) if mixed and not value.startswith("/") else value

    def phone(self, match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match[0])
        return self.learn("phone", match[0]) if 10 <= len(digits) <= 15 else match[0]

    def token(self, match: re.Match[str]) -> str:
        return self.learn("secret", match[0]) if secret_like(match[0]) else match[0]

    def card(self, match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match[0])
        separated = digits != match[0]
        fits = len(digits) in (15, 16) or (separated and 13 <= len(digits) <= 19)
        return self.learn("card", digits) if fits and luhn(digits) else match[0]

    def kind_of(self, name: str) -> str | None:
        if NOT_CODE_KEYS.search(name):
            return None
        rules: list[tuple[re.Pattern[str], str]] = [
            (ID_KEYS, "id"),
            (CARD_KEYS, "card"),
            (SECRET_KEYS, "secret"),
            (CODE_KEYS, "code"),
            (EMAIL_KEYS, "email"),
            (PHONE_KEYS, "phone"),
            (ADDRESS_KEYS, "address"),
        ]
        for pattern, kind in rules:
            if pattern.search(name):
                return kind
        if NAME_KEYS.search(name) and not NOT_NAME_KEYS.search(name):
            return "name"
        return None

    def keyed(self, key: str, value: Json) -> Json | None:
        if not isinstance(value, str | int) or isinstance(value, bool) or value == "":
            return None
        text = str(value)
        if PLACEHOLDER.fullmatch(text.strip()):
            return text
        name = snake(key)
        kind = self.kind_of(name)
        if kind is None or (kind == "secret" and not isinstance(value, str)) or not shaped(kind, text, name):
            return None
        if kind == "name" and EMAIL.fullmatch(text.strip()):
            kind = "email"
        if kind == "secret" and (scheme := re.fullmatch(r"(\w+)\s+(\S+)", text.strip())):
            return f"{scheme[1]} {self.learn('secret', scheme[2])}"
        if (
            kind == "name"
            and LOGIN_KEYS.search(name)
            and not PLACEHOLDER.search(text)
            and not re.search(r"\s", text.strip())
        ):
            self.learn("name", text)
            return self.placeholder(*self.remember("name", text))
        if kind != "name" and PLACEHOLDER.search(self.literals(text)):
            return self.leftovers(kind, self.text(text))
        return self.learn(kind, text)

    def leftovers(self, kind: str, text: str) -> str:
        out: list[str] = []
        for part in re.split(f"({PLACEHOLDER.pattern})", text):
            core = part.strip(" ,;:/#-_.\n\t")
            if PLACEHOLDER.fullmatch(part) or not core:
                out.append(part)
                continue
            raw = (
                re.search(r"\d", core) and re.search(r"[A-Za-z]{2}", core)
                if kind == "address"
                else LEFTOVER.search(core)
            )
            out.append(part.replace(core, self.learn(kind, core)) if raw else part)
        return "".join(out)

    def person(self, record: dict[str, Json], parent: str = "") -> None:
        keys = {snake(k): v for k, v in record.items()}
        name = keys.get("name")
        under_people = self.kind_of(snake(parent)) == "name"
        by_keys = bool(BUSINESS_KEYS & set(keys)) and not under_people
        business = by_keys or (isinstance(name, str) and bool(BUSINESS_NAME.search(name)))
        personal = any(p.search(k) for k in keys for p in PERSON_KEYS) or under_people
        if under_people and not business:
            for key in PART_KEYS & set(keys):
                part = keys[key]
                if isinstance(part, str) and shaped("name", part, "name"):
                    self.learn("name", part)
        if isinstance(name, str) and name and personal and not business and shaped("name", name, "name"):
            self.learn("name", name)
        if MESSAGE_KEYS & set(keys):
            for key in ("to", "cc", "bcc", "from", "reply_to"):
                for who in self.addressees(keys.get(key)):
                    if EMAIL.fullmatch(who):
                        self.learn("email", who)
                    elif shaped("name", who, "name"):
                        self.learn("name", who)

    def addressees(self, value: Json) -> list[str]:
        items = value if isinstance(value, list) else [value]
        return [i.strip() for i in items if isinstance(i, str) and i.strip() and not PLACEHOLDER.fullmatch(i.strip())]

    def value(self, value: Json, key: str = "", depth: int = 0) -> Json:
        if depth > MAX_DEPTH:
            return "<nested too deep to keep>"
        if key and (replaced := self.keyed(key, value)) is not None:
            return replaced
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.value(item, key, depth + 1) for item in value]
        if isinstance(value, dict):
            self.person(value, key)
            for k, v in value.items():
                self.keyed(k, v)
            return {self.text(k): self.value(v, k, depth + 1) for k, v in value.items()}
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
