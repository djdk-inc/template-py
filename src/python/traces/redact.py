import hashlib
import hmac
import os
import re
import secrets
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, quote_plus, unquote, unquote_plus

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None
type Owner = tuple[str, str]

KINDS = ("name", "email", "phone", "address", "code", "card", "secret", "id")
PLACEHOLDER = re.compile(rf"<(?:{'|'.join(KINDS)})-\d+>")
NAMES_FILE = Path("~/.config/traces/names.txt")
KEY_FILE = Path("~/.config/traces/key")
SHORT_NUMBER_KINDS = {"code", "card", "id", "address", "secret"}
WORD = re.compile(r"[^\W_]+")
IDENTIFIER = re.compile(r"[a-z_$][A-Za-z0-9_$.-]{0,63}")
NOT_PHONE_BEFORE = re.compile(
    r"(?i)\b(?:order|invoice|ref|reference|confirmation|tracking|ticket|case|po|receipt|booking)"
    r"\s*(?:#|no\.?|number|id)?\s*[:#]?\s*$"
)
UPPER = "A-Z\u00c0-\u00d6\u00d8-\u00de\u0100-\u024f\u1e00-\u1eff\u0391-\u03a9\u0410-\u042f"
LOWER = "a-z\u00df-\u00f6\u00f8-\u00ff\u0100-\u024f\u1e00-\u1eff\u03b1-\u03c9\u0430-\u044f'\u2019"
JOINED = rf"(?:['\u2019-]?[{UPPER}][{LOWER}]+)*"
CAPITAL_RUN = re.compile(
    rf"(?<![^\W\d_])[{UPPER}][{LOWER}]+{JOINED}(?:[ \t]+[{UPPER}][{LOWER}]*{JOINED}){{1,3}}(?![^\W\d_])"
)
LEFTOVER = re.compile(r"[^\W_]{4,}")
MAX_DEPTH = 200
REPLAY_BASE = 1000
NOT_SECRET_WORDS = {"none", "null", "true", "false", "bearer", "basic", "token", "redacted", "unset", "empty"}

DOCUMENT_PARENTS = re.compile(r"(?:^|_)(?:(?:identity_|travel_)?documents?|passports?|ids)$")
LOYALTY_PARENTS = re.compile(
    r"(?:^|_)(?:loyalty(?:_?(?:programs?|numbers?|accounts?))?|frequent_?flyers?|rewards|memberships?)$"
)
DOCUMENT_FIELDS = {"number", "unique_identifier", "document_number", "value", "member_id", "membership_number", "id"}
LOGIN_SIBLINGS = {"user", "username", "user_name", "login", "userid", "user_id"}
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
    r"(?:^|_)(?:card_?number|card_?no|pan|exp|expiry|expiration|(?:card_?)?exp_?date|exp_?month|exp_?year|card_?exp)$"
)
ID_KEYS = re.compile(
    r"(?:^|_)(?:ssn|sin|social_?security(?:_?number)?|passport(?:_?number|_?no)?|national_?id|tax_?id|tin|"
    r"drivers?_?licen[cs]e(?:_?(?:number|no))?|dl_?number|licen[cs]e_?number|dob|date_?of_?birth|birth_?date|birthday|"
    r"(?:bank_?)?account_?(?:number|no)|bank_?account|routing_?(?:number|no)?|aba|iban|sort_?code|bsb|"
    r"acct(?:_?(?:number|no|num))?|born_?on|unique_identifier|document_?(?:number|no)|passport_?id|"
    r"known_?traveler(?:_?(?:number|no|id))?|ktn|redress(?:_?(?:number|no))?|"
    r"frequent_?flyer(?:_?(?:number|no|id))?|loyalty_?(?:number|no|id)|membership_?(?:number|no)|"
    r"aadhaa?r(?:_?(?:number|no))?|cpf|cnpj|nric|nino|pesel|curp|dni|nie|bsn|personnummer|codice_?fiscale|ssn_?last4)$"
)
PEOPLE = (
    r"contact|recipient|sender|customer|client|driver|courier|owner|guest|attendee|passenger|traveler|traveller|"
    r"patient|member|buyer|seller|payee|payer|organizer|organiser|requester|assignee|reviewer|author|person|"
    r"user|account_?holder|cardholder|beneficiary|employee|manager|friend|spouse|partner|parent|child|doctor|"
    r"dentist|nurse|rider|agent|tenant|landlord|student|teacher|coach|caller|invitee|participant|signer|"
    r"children|kids?|people|persons|family|household|guardian|physician|visitor|applicant|receiver|holder|"
    r"recipient|consignee|insured|subscriber|claimant|resident|occupant|caregiver|attorney|lawyer|witness|"
    r"ship_?to|bill_?to|deliver_?to|addressee|emergency_?contact|next_?of_?kin|who|provider|clinician|therapist|"
    r"technician|sales_?rep|rep|instructor|worker|pcp|shopper|dasher|staff|surgeon|pharmacist|counselor|counsellor|"
    r"hygienist|dietitian|tutor|cleaner|nanny|sitter|walker|plumber|electrician|contractor|handyman|stylist|trainer|"
    r"supervisor|reports_?to|approver|candidate|booker|pax|interviewer|recruiter|referrer|referee|mentor|mentee|"
    r"hiring_?manager|line_?manager|delegate|chaperone|companion|lead_?passenger"
)
NAME_KEYS = re.compile(
    rf"(?:^|_)(?:(?:{PEOPLE})s?(?:_?(?:name|names|full_?name|first_?name|last_?name))?|"
    r"(?:first|last|full|given|family|middle|maiden|nick|display|legal|preferred|real|sur|fore)_?name|names|username|"
    r"attn|signed_?by|name_?on_?card)$"
)
EXPLICIT_NAME_KEYS = re.compile(r"(?:^|_)(?:(?:first|last|full|given|family|middle|sur|fore)_?name|surname|forename)$")
LOGIN_KEYS = re.compile(r"(?:^|_)(?:username|user_?name|login|handle|nick_?name|display_?name)$")
NOT_NAME_KEYS = re.compile(
    r"(?:file|tab|sheet|product|item|store|app|step|command|tool|event|kind|host|package|model|branch|repo|"
    r"bucket|table|column|field|queue|topic|channel|project|service|domain|device|brand|company|business|"
    r"merchant|vendor|org|organization|organisation|team|plan|category|city|country|state|region|street|label|"
    r"title|role|type|class|bank|school|venue|place|restaurant|hotel|airline|airport|station|course|dish|recipe|"
    r"group|list|folder|doc|document|page|site|server|cluster|namespace|pod|image|container|job|workflow|zone|"
    r"network|font|color|colour|style|theme|tag|metric|test|feature|flag|env|variable|var|param|attribute|attr|"
    r"property|prop|method|function|func|module|library|lib|dataset|database|db|schema|index|key|secret|cookie|"
    r"header|stage|status|plugin|extension|skill|agent_?type|unit|account|workspace|org_?unit|calendar|playlist|"
    r"album|song|track|show|movie|book|game|font|asset|resource|bundle|release|version|tier|sku|currency)_?names?$"
)
GENERIC_NAME_KEY = re.compile(r"._name$|._by$|(?:^|_)assigned_to$")
ADDRESS_KEYS = re.compile(
    r"(?:^|_)(?:address|street|addr|address_?line_?\d?|address_?\d|street_?\d|line_?[12]|postal_?code|post_?code|zip(?:_?code)?|ship_?to|"
    r"bill_?to|delivery_?address|home_?address|mailing_?address|billing_?address|shipping_?address|pickup_?address|"
    r"dropoff_?address|residential_?address)$"
)
STREET_KEYS = re.compile(r"(?:^|_)(?:street|street_?name|road|address_?line_?1|line_?1|address1)$")
HOUSE_KEYS = re.compile(r"(?:house_?|street_?|building_?)?(?:num|number|no|nr)|house|building")
HOUSE_PREFIX = re.compile(r"(?<![\w$.])\d{1,6}-(?=<address-\d+>)")
POSTAL_KEYS = re.compile(r"(?:^|_)(?:postal|post|zip)_?code$")
EMAIL_KEYS = re.compile(r"(?:^|_)(?:email|e_?mail|emails)(?:_?address)?$")
PHONE_KEYS = re.compile(r"(?:^|_)(?:phone|mobile|cell_?phone|tel|telephone|sms|whatsapp|fax)(?:_?number)?s?$")
PERSON_KEYS = (EMAIL_KEYS, PHONE_KEYS, ADDRESS_KEYS)
MESSAGE_KEYS = {"subject", "body", "message", "text", "html"}
BUSINESS_NAME = re.compile(
    r"(?:\w['\u2019]s\b|\b(?:Inc|LLC|Ltd|Co|Corp|Market|Store|Shop|Cafe|Restaurant|Bakery|Grocery|Pharmacy|"
    r"Bank|Hotel|Foods|Supermarket|Deli|Bar|Grill|Kitchen|Salon|Clinic|Hospital)\b)"
)
PART_KEYS = {"first", "last", "given", "family", "surname", "middle", "forename"}
GDS_NAME = re.compile(r"[A-Z][A-Z'-]+(?: [A-Z][A-Z'-]+)*/[A-Z][A-Z'-]+(?: [A-Z][A-Z'-]+)*")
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
    r"|(?<![\w+.])(?<!\d )(?:00\d{1,3}[\s.-]?|0)\d{1,4}[\s.-]\d{3,4}[\s.-]\d{3,4}(?!\w|[\s.-]\d)"
    r"|(?<![\w+.])(?<!\d )0\d(?:[\s.-]\d{2}){4}(?!\w|[\s.-]\d)"
    r"|(?<![\w+.])(?<!\d )0\d{1,4}[\s.-]\d{5,8}(?!\w|[\s.-]\d)"
    r"|(?<![\w+.])\(0\d{1,4}\)\s?\d{3,4}[\s.-]?\d{3,4}(?!\w|[\s.-]\d)"
    r"|(?<![\w+.])\(\d{2,3}\)\s?\d{4,5}-\d{4}(?!\w)"
    r"|(?<![\w+.])(?<!\d )07\d{3}[\s.-]?\d{6}(?!\w|[\s.-]\d)"
    r"|(?<![\w+.])8[ \t]?\(\d{3,5}\)[ \t]?\d{1,3}-\d{2}-\d{2}(?!\d)"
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
STREET_START = (
    r"(?<![\w$.])(?:(?:Unit|Flat|Apt|Suite)\s*\d+[A-Za-z]?\s*/\s*)?\d{1,6}(?:-\d{1,6})?[A-Za-z]?"
    r"(?:\s+(?:[NSEW]|NE|NW|SE|SW))?(?:\s+[A-Z0-9][\w'.-]*){1,4}\s+"
)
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
    r"(?<![\w$.])\d{2,6}(?:\s+(?:[a-z][\w'-]*|\d+(?:st|nd|rd|th)))(?:\s+(?:[a-z][\w'-]*|\d+(?:st|nd|rd|th))){0,2}\s+(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|lane|ln|"
    r"court|ct|place|pl|parkway|pkwy|terrace|crescent|way|dr|cir|circle|trl|trail|hwy|highway)\b\.?"
    r"(?:,?\s*(?:#|apt\.?|unit|suite|ste\.?)\s*[\w-]+)?(?:,?\s+[a-z]+(?:\s[a-z]+)?,?\s+[a-z]{2}(?:\s+\d{5})?(?!\w))?"
)
UK_POSTCODE = r"[A-Z]{1,2}\d[A-Z\d]?[ \t]?\d[A-Z]{2}"
UK_ADDRESS = re.compile(
    rf"(?<![\w$.])\d{{1,5}}[A-Za-z]?[ \t]+[A-Z][a-z]+(?:[ \t][A-Z][a-z]+){{0,2}},[ \t]*"
    rf"[A-Z][a-z]+(?:[ \t][A-Z][a-z]+){{0,2}},?[ \t]+{UK_POSTCODE}(?![\w-])"
)
IN_ADDRESS = re.compile(
    r"(?i:\b(?:flat|apartment|apt|house|door|plot|villa)\b\.?[ \t]*(?:no\.?[ \t]*)?)\d+[A-Za-z]?(?:-\d+)?,"
    r"(?:[ \t]*[^,\n]{2,40},){1,5}[ \t]*[A-Z][a-z]+(?:[ \t][A-Z][a-z]+)?[ \t]*[-\u2013]?[ \t]*\d{6}(?!\d)"
)
SSR_DOCS = re.compile(
    r"(?i)(\bSSR[ \t]+DOCS[ \t]+\S+[ \t]+\S+[ \t]+[A-Z]/[A-Z]{3}/)([A-Z0-9]+)(/[A-Z]{3}/)(\d{2}[A-Z]{3}\d{2})"
    r"(/[MFU]I?/\d{2}[A-Z]{3}\d{2}/)([^\s/]+)(/)([^\s/]+)"
)
PO_BOX = re.compile(r"(?i)\bP\.?\s?O\.?\s+Box\s+\d+")
CODE_WORDS = (
    r"code|otp|pin|passcode|verification|one[- ]time|security code|2fa|mfa|combo|lockbox|"
    r"bestätigungscode|sicherheitscode|"
    r"anmeldecode|verifizierungscode|zugangscode|código|codigo|codice|kod|код|코드|인증번호"
)
CJK_CODE_WORDS = r"認証コード|確認コード|ワンタイムパスワード|コード|验证码|驗證碼|校验码"
NOT_CODE_WORDS = (
    r"(?:promo|coupon|discount|error|status|zip|area|country|currency|product|item|exit|http|tax|postal|"
    r"confirmation|booking|reservation|order|tracking|reference|discount|airport|fare|class|seat)"
)
CODE_VALUE = (
    r"(?:\d{2}(?:-\d{2}){2,3}(?![\d-])|\d{3}[- ]\d{3}|(?=[A-Z0-9-]*\d)[A-Z0-9]{3}-[A-Z0-9]{3,4}(?![\w-])|"
    r"(?:\d ){3,7}\d|\d{2}(?: \d{2}){2,3}(?!\d)|\d{4,8}|(?=[A-Z0-9]*\d)[A-Z0-9]{6,8})"
)
CODE = re.compile(
    rf"(?i)((?:\b(?:{CODE_WORDS})\b|{CJK_CODE_WORDS})(?:<(?!code-|card-)[^>\n]{{0,20}}>|(?![.!?]\s)[^\d<]){{0,60}}?)"
    rf"(?<![\d$.])({CODE_VALUE})(?!\d|\.\d|[A-Za-z])"
)
CODE_FIRST = re.compile(
    rf"(?i)(?<![\d$.])(\d{{3}}[- ]\d{{3}}|\d{{4,8}})(?!\d|\.\d)"
    rf"(?=\s+(?:is|=|:|as|est|es|ist|é|è)\s+(?:(?![.!?]\s)[^\n]){{0,48}}?\b(?:{CODE_WORDS})\b)"
)
NOT_CODE_BEFORE = re.compile(rf"(?i)\b{NOT_CODE_WORDS}\s+$")
CODE_ENTER = re.compile(
    r"(?i)(\b(?:enter|use|type|input)\s+)(\d{4,8})\b(?=[^\n]{0,40}\b(?:verify|confirm|code|pin|sign|log|access))"
)
PASSWORD_TEXT = re.compile(
    r"(?i)((?<![^\W_])(?:password|passwd|pwd|pw|passphrase|pin)(?:\"?\s*[:=]\s*\"?"
    r"|\s+(?:is|was)\s+(?:(?:set|changed|reset)\s+to\s+)?|\s+(?:set|changed|reset)\s+to\s+"
    r"|\s+(?=[^\s,;\"]*\d)(?=[^\s,;\"]*[A-Za-z])))(?!is\b|was\b|not\b|set\b)([^\s,;\"]+)"
)
SECRET_ASSIGN = re.compile(
    r"(?i)(\b(?:client_?secret|api_?key|apikey|app_?secret|access_?token|refresh_?token|auth_?token|secret_?key|"
    r"private_?key|secret)\s*[=:]\s*\"?)(?!(?:none|null|true|false|unset|empty|redacted)\b)([^\s,;&\"'<>]{6,})"
)
SSN = re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])|(?<!\d)(?<!\d )\d{3} \d{2} \d{4}(?!\d| \d)")
URL_PASSWORD = re.compile(r"(://[^:/\s@<>]+:)([^@/\s<>]+)(?=@)")
QUERY_VALUE = re.compile(r"(?<=[?&])([\w.-]+=)([^&\s#\"'<>]+)")
INITIAL = re.compile(rf"(?<![^\W\d_])[{UPPER}]\.[ \t]?(?=<name-\d+>)")
EU_STREET = (
    r"rue|avenue|av\.|boulevard|bd|place|chemin|allée|impasse|quai|via|viale|piazza|corso|calle|avenida|carrer|"
    r"avinguda|rua|praça|strada|plaza|paseo|camino|ulica|ul\."
)
POST_TAIL = r"(?:,?[ \t]*(?:\d{2}-\d{3}|\d{4,5})[ \t]+[A-ZÀ-ÞĀ-ɏ][\wÀ-ɏ-]+)?"
EU_ADDRESS = re.compile(
    rf"(?i:(?<![\w$.])\d{{1,5}}[a-z]?,?[ \t]+(?:{EU_STREET})[ \t]+)(?:[\wÀ-ÿ'\u2019-]+[ \t]?){{1,4}}{POST_TAIL}"
    rf"|(?<![\w])[A-ZÄÖÜ][\wäöüß-]*(?:straße|strasse|str\.|weg|platz|gasse|allee|ring|damm|ufer|laan|straat|gracht|"
    rf"plein|vej|gade|gatan|vägen|veien)[ \t]+\d{{1,5}}[a-z]?{POST_TAIL}"
    rf"|(?<![\w])(?:Calle|Via|Rua|Avenida|Carrer|Avinguda|Rue|Plaza|Paseo|ul\.|al\.|ulica|aleja)[ \t]+"
    rf"(?:[\wÀ-ɏ'\u2019-]+[ \t]){{1,4}},?[ \t]*"
    rf"\d{{1,5}}[a-z]?{POST_TAIL}"
)
JP_ADDRESS = re.compile(
    r"(?<![\w-])\d{1,4}-\d{1,4}(?:-\d{1,4})?[ \t]+[A-Z][\w-]+,[ \t]*[A-Z][\w]*-(?:ku|shi|machi|cho|gun)\b"
    r"(?:,[ \t]*[A-Z][\w-]+)*(?:[ \t]+\d{3}-\d{4})?|〒\d{3}-\d{4}"
)
ADDRESS_REMNANT = re.compile(
    r"(<address-\d+>(?:,?[ \t]*[^\W\d_](?:[^\W\d_]|['.])*(?![\w])"
    r"(?:[ \t]+[^\W\d_](?:[^\W\d_]|['.])*(?![\w])){0,2}(?:[ \t]*-[ \t]*[A-Z]{2})?,?[ \t]*"
    r"|[ \t]?(?:(?:VIC|NSW|QLD|SA|WA|TAS|ACT|NT)[ \t]+)?))"
    r"((?:[A-Z]{1,2}\d[A-Z\d]?[ \t]?\d[A-Z]{2}|\d{3}-\d{4}|\d{5}-\d{3}|\d{4,5}(?:-\d{3,4})?))"
    r"(?![\w-])"
)
ACCOUNT_TEXT = re.compile(r"(?i)\b((?:bank |checking |savings )?account\s*[:#]?\s*)(\d{8,17})(?!\d)")
LOCAL_PHONE = re.compile(
    r"(?i)(\b(?:call|text|phone|tel|cell|mobile|ph|whatsapp)\b\.?:?\s*(?:me\s+)?(?:at\s+|on\s+)?)"
    r"(\d{3}-\d{4}|[6-9]\d{4}[ -]?\d{5})(?![\w-])"
)
UNIT_START = re.compile(r",\s*(?:#|Apt\b|Apartment\b|Unit\b|Suite\b|Ste\b|Fl\b|Floor\b)", re.IGNORECASE)
CITY_STATE = re.compile(
    r"\s+[A-Z][A-Za-z.'-]+(?:\s[A-Z][A-Za-z.'-]+){0,2},?\s+[A-Z]{2}(?:\s+\d{5}(?:-\d{4})?)?$"
    r"|,?\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?$"
)
ZIP_END = re.compile(r"(?<!\d)\d{5}(?:-\d{4})?$")
TITLES = {"dr", "mr", "mrs", "ms", "mx", "prof", "rev", "fr", "sir", "dame", "hon", "jr", "sr"}
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,3})?\b")
NI_NUMBER = re.compile(r"\b[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z] ?\d{2} ?\d{2} ?\d{2} ?[A-D]\b")
ID_TEXT = re.compile(
    r"(?i)\b((?:SSN|social security(?: number| no\.?)?|SIN|social insurance(?: number)?|"
    r"passport(?: number| no\.?| #)?|date of birth|DOB|born(?: on)?|"
    r"(?:bank )?account(?: number| no\.?| #)|acct(?: #| no\.?)?|routing(?: number| no\.?)?|ABA|sort code|IBAN|"
    r"national insurance(?: number)?|NI number|tax id|TIN|ITIN|EIN|driver'?s? licen[cs]e(?: number| no\.?| #)?|"
    r"DL ?(?:#|number|no\.?)|known traveler(?: number| no\.?| #)?|KTN|redress(?: number| no\.?| #)?|"
    r"frequent flyer(?: number| no\.?| #)?|loyalty(?: number| no\.?| #)|member(?:ship)? (?:number|no\.?|#)|"
    r"Aadhaa?r|CPF|CNPJ|NRIC|PESEL|CURP|DNI)(?![^\W\d_])\s*[:#]?\s*)"
    r"([A-Z0-9](?:[A-Z0-9./-]| (?=[A-Z0-9]*\d)){3,22}[A-Z0-9])"
)
DATE_WORDS = r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
DOB_TEXT = re.compile(
    rf"(?i)\b((?:date of birth|DOB|born(?: on)?|birthday)\s*[:#]?\s*)"
    rf"(\d{{1,2}}\s+(?:{DATE_WORDS})[a-z]*\.?,?\s+\d{{4}}|(?:{DATE_WORDS})[a-z]*\.?\s+\d{{1,2}},?\s+\d{{4}})"
)
EXPIRY_TEXT = re.compile(r"(?i)\b(exp(?:iry|ires|iration)?(?: date)?\s*[:.]?\s*)(\d{1,2}\s?/\s?\d{2,4})(?![\d/])")
CVV_TEXT = re.compile(r"(?i)\b((?:cvv2?|cvc|csc)\s*[:#]?\s*)(\d{3,4})(?!\d)")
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


def capital(word: str) -> bool:
    first = word[:1]
    return first.isalpha() and (first.isupper() or first.lower() == first.upper())


NOT_SECRET_ID = re.compile(
    r"(?:ch|py|pi|pm|cus|evt|in|ii|sub|si|price|prod|txn|po|tr|re|dp|seti|src|card|ba|acct|file|cs_test|cs_live|"
    r"pk_test|pk_live|plink|inv|ord|msg|req|job|run)_"
)


def iban_ok(text: str) -> bool:
    compact = text.replace(" ", "").upper()
    if sum(c.isdigit() for c in compact) < 6 or not 15 <= len(compact) <= 34:
        return False
    moved = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in moved)) % 97 == 1


def luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def secret_like(text: str) -> bool:
    if NOT_SECRET_ID.match(text) or not any(c.isupper() for c in text):
        return False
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


def trace_key(create: bool) -> bytes | None:
    given = os.environ.get("TRACES_KEY", "").strip()
    if given:
        return given.encode()
    path = Path(os.environ.get("TRACES_KEY_FILE", str(KEY_FILE))).expanduser()
    if path.is_file():
        return path.read_text(encoding="utf-8").strip().encode() or None
    if not create:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(secrets.token_hex(32) + "\n")
    except OSError:
        return None
    return path.read_text(encoding="utf-8").strip().encode()


def key_id(key: bytes) -> str:
    return hashlib.sha256(b"traces-key-id:" + key).hexdigest()[:12]


def normal(kind: str, value: str) -> str:
    text = unicodedata.normalize("NFC", value).strip().lower()
    if kind == "phone":
        digits = re.sub(r"\D", "", text)
        return digits[-9:] if len(digits) >= 9 else digits
    if kind == "card" and re.fullmatch(r"[\d\s-]{13,23}", text):
        return re.sub(r"\D", "", text)
    return text


def digest(key: bytes, kind: str, value: str) -> str:
    return hmac.new(key, f"{kind}:{normal(kind, value)}".encode(), hashlib.sha256).hexdigest()[:24]


def configured_names() -> list[str]:
    names = [n.strip() for n in os.environ.get("TRACES_REDACT_NAMES", "").split(",")]
    path = Path(os.environ.get("TRACES_NAMES_FILE", str(NAMES_FILE))).expanduser()
    if path.is_file():
        names += [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    return sorted({n for n in names if len(n) >= 2}, key=len, reverse=True)


def name_parts(literal: str) -> list[str]:
    found: list[str] = []
    for word in NAME_PART.findall(literal):
        if not capital(word) or word.lower() in TITLES:
            continue
        found.append(word)
        found += [piece for piece in re.split(f"[{APOSTROPHES}]", word) if piece != word and capital(piece)]
    if not found and all(PERSON_WORD.fullmatch(w) and w == w.lower() for w in literal.split()):
        found = [w for w in NAME_PART.findall(literal) if len(w) >= 2]
    return [part for part in found if len(part) >= 2 or not part.isascii()]


PERSON_WORD = re.compile(rf"[^\W\d_]+(?:[.{APOSTROPHES}][^\W\d_]*)*")


def person_shaped(text: str) -> bool:
    words = text.split()
    return (
        2 <= len(words) <= 4
        and all(capital(w) and PERSON_WORD.fullmatch(w) for w in words)
        and any(not w.isupper() for w in words)
    )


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
        if POSTAL_KEYS.search(name) or re.search(r"(?:^|_)street(?:_?name)?$", name):
            return len(text.strip()) >= 3
        return len(text) >= 5 and (digits > 0 or " " in text.strip())
    if kind == "secret":
        return len(text) >= 4 and text.strip().lower() not in NOT_SECRET_WORDS
    if kind == "id":
        return digits >= 4 or (digits >= 1 and len(text.strip()) >= 6 and not re.search(r"\s", text.strip()))
    if GDS_NAME.fullmatch(text.strip()):
        return True
    if digits and not LOGIN_KEYS.search(name):
        return False
    if GENERIC_NAME_KEY.search(name) and not NAME_KEYS.search(name):
        return person_shaped(text.strip())
    letters = re.search(r"[^\W\d_]", text)
    if letters and lower_person(text, name):
        return True
    return bool(letters) and (bool(LOGIN_KEYS.search(name)) or any(capital(w) for w in NAME_PART.findall(text)))


def lower_person(text: str, name: str) -> bool:
    words = text.split()
    if not words or not all(PERSON_WORD.fullmatch(w) and w == w.lower() for w in words):
        return False
    if EXPLICIT_NAME_KEYS.search(name):
        return len(words) <= 4
    return not LOGIN_KEYS.search(name) and 2 <= len(words) <= 4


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
    origin: dict[str, tuple[str, str]] = field(default_factory=lambda: {})
    cjk: set[str] = field(default_factory=lambda: set())

    def __post_init__(self) -> None:
        for name in self.names:
            self.learn("name", name)

    def placeholder(self, kind: str, value: str) -> str:
        key = (kind, normal(kind, value))
        if key not in self.seen:
            self.counts[kind] = self.counts.get(kind, 0) + 1
            self.seen[key] = f"<{kind}-{self.base + self.counts[kind]}>"
            self.origin[self.seen[key]] = key
        return self.seen[key]

    def digests(self, key: bytes, used: Iterable[str]) -> dict[str, str]:
        found = {p: self.origin[p] for p in used if p in self.origin}
        return {p: digest(key, kind, value) for p, (kind, value) in sorted(found.items())}

    def owner_of(self, literal: str) -> Owner | None:
        return self.exact.get(literal) or self.loose.get(literal.lower()) or self.numbers.get(literal)

    def bind(self, literal: str, owner: Owner) -> None:
        if literal.isdigit():
            short_ok = owner[0] in SHORT_NUMBER_KINDS and len(literal) >= 4
            if (len(literal) >= 6 or short_ok) and literal not in self.numbers:
                self.numbers[literal] = owner
                self.index(literal, 2)
        elif owner[0] == "name" or len(literal) <= 3:
            cased = {literal, literal.title(), literal.upper()}
            lower = literal.lower()
            for variant in cased:
                if variant not in self.exact:
                    self.exact[variant] = owner
                    table = 4 if CJK.search(variant) else 3 if variant.islower() and len(variant) >= 4 else 0
                    self.index(variant, table)
            if owner[0] == "name" and len(literal) >= 4 and lower not in self.exact:
                self.exact[lower] = owner
                self.index(lower, 3)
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
        core = value.strip()
        if core and core != value:
            start = value.index(core)
            return value[:start] + self.learn(kind, core) + value[start + len(core) :]
        if PLACEHOLDER.fullmatch(core):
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
        if table == 4:
            self.cjk.add(literal)
            return
        words = WORD.findall(literal)
        if words:
            self.first.setdefault(words[0].lower(), set()).add((table, literal))

    def patterns(self, text: str) -> list[re.Pattern[str]]:
        found: set[tuple[int, str]] = set()
        for word in {w.lower() for w in WORD.findall(text)}:
            found |= self.first.get(word, set())
        if self.cjk and CJK.search(text):
            found |= {(4, literal) for literal in self.cjk}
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
            (3, 0, r"(?<![\w?&.])(?<!\w-)", r"(?![\w=/]|-\w)"),
            (4, 0, "", ""),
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
        if not self.first and not self.cjk:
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
        first = self.text(text)
        pieces = re.split(f"({PLACEHOLDER.pattern})", first)
        spaced = "".join(p if PLACEHOLDER.fullmatch(p) else re.sub(r"[-_]+", " ", p) for p in pieces)
        done = self.text(spaced)
        out = done if done != spaced else first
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
        text = unicodedata.normalize("NFC", text)
        if "=" in text and ("%" in text or "+" in text):
            text = QUERY_VALUE.sub(self.query, text)
        for match in DISPLAY_NAME.finditer(text):
            self.learn("name", match[1])
        text = self.literals(text)
        text = self.sub(BEARER, lambda m: f"{m[1]} {self.learn('secret', m[2])}", text)
        text = self.sub(KNOWN_TOKENS, lambda m: self.learn("secret", m[0]), text)
        text = self.sub(AWS_SECRET, self.aws, text)
        text = self.sub(PASSWORD_TEXT, lambda m: m[1] + self.learn("secret", m[2]), text)
        text = self.sub(SECRET_ASSIGN, lambda m: m[1] + self.learn("secret", m[2]), text, value=2)
        text = self.sub(SSR_DOCS, self.ssr_docs, text)
        text = self.sub(URL_PASSWORD, lambda m: m[1] + self.learn("secret", m[2]), text)
        text = self.sub(EMAIL, lambda m: self.learn("email", m[0]), text)
        text = self.sub(CARD, self.card, text)
        text = self.sub(CODE, self.code, text, value=2)
        text = self.sub(CODE_FIRST, lambda m: self.learn("code", m[1]), text)
        text = self.sub(CODE_ENTER, lambda m: m[1] + self.learn("code", m[2]), text, value=2)
        text = self.sub(SSN, lambda m: self.learn("id", m[0]), text)
        text = self.sub(EXPIRY_TEXT, lambda m: m[1] + self.learn("card", m[2]), text, value=2)
        text = self.sub(CVV_TEXT, lambda m: m[1] + self.learn("code", m[2]), text, value=2)
        text = self.sub(DOB_TEXT, lambda m: m[1] + self.learn("id", m[2]), text, value=2)
        text = self.sub(IBAN, lambda m: self.learn("id", m[0]) if iban_ok(m[0]) else m[0], text)
        text = self.sub(ID_TEXT, self.id_text, text, value=2)
        text = self.sub(ACCOUNT_TEXT, lambda m: m[1] + self.learn("id", m[2]), text, value=2)
        text = self.sub(NI_NUMBER, lambda m: self.learn("id", m[0]), text)
        text = self.sub(CARD, self.card, text)
        text = self.sub(PO_BOX, lambda m: self.learn("address", m[0]), text)
        text = self.sub(ADDRESS, self.address, text)
        text = self.sub(NO_TYPE_ADDRESS, self.address, text)
        text = self.sub(LOWER_ADDRESS, self.address, text)
        text = self.sub(EU_ADDRESS, lambda m: self.learn("address", m[0]), text)
        text = self.sub(JP_ADDRESS, lambda m: self.learn("address", m[0]), text)
        text = self.sub(UK_ADDRESS, self.address, text)
        text = self.sub(IN_ADDRESS, lambda m: self.learn("address", m[0]), text)
        text = (
            self.sub(ADDRESS_REMNANT, lambda m: m[1] + self.learn("address", m[2]), text, value=2)
            if "<address-" in text
            else text
        )
        text = self.sub(PHONE, self.phone, text)
        text = self.sub(LOCAL_PHONE, lambda m: m[1] + self.learn("phone", m[2]), text, value=2)
        text = self.sub(TOKEN, self.token, text)
        text = HOUSE_PREFIX.sub("", text) if "<address-" in text else text
        return (
            INITIAL.sub(lambda m: self.learn("name", m[0].rstrip()) + m[0][len(m[0].rstrip()) :], text)
            if "<name-" in text
            else text
        )

    def address(self, match: re.Match[str]) -> str:
        text = match[0]
        cut = next((m.start() for m in re.finditer(",", text) if not UNIT_START.match(text, m.start())), None)
        if cut is None and (tail := CITY_STATE.search(text)) and tail.start() > 0:
            cut = tail.start()
        if cut is None:
            return self.learn("address", text)
        street, tail_text = text[:cut], text[cut:]
        if zip_code := ZIP_END.search(tail_text):
            tail_text = tail_text[: zip_code.start()] + self.learn("address", zip_code[0])
        return self.learn("address", street) + tail_text

    def ssr_docs(self, match: re.Match[str]) -> str:
        return (
            match[1]
            + self.learn("id", match[2])
            + match[3]
            + self.learn("id", match[4])
            + match[5]
            + self.learn("name", match[6])
            + match[7]
            + self.learn("name", match[8])
        )

    def id_text(self, match: re.Match[str]) -> str:
        return match[1] + self.learn("id", match[2]) if sum(c.isdigit() for c in match[2]) >= 4 else match[0]

    def query(self, match: re.Match[str]) -> str:
        raw = match[2]
        if "%" not in raw and ("+" not in raw or "@" in raw):
            return match[0]
        plus = "+" in raw and "@" not in raw
        decoded = unquote_plus(raw) if plus else unquote(raw)
        if "%" in decoded or "=" in decoded:
            return match[0]
        done = self.text(decoded)
        if done == decoded:
            return match[0]
        safe = "".join(c for c in "@:/,;$!*'()~+" if c in raw and not (plus and c == "+"))
        return match[1] + (quote_plus(done, safe=safe) if plus else quote(done, safe=safe))

    def sub(self, pattern: re.Pattern[str], fill: Callable[[re.Match[str]], str], text: str, value: int = 0) -> str:
        taken = [m.span() for m in PLACEHOLDER.finditer(text)]
        if not taken:
            return pattern.sub(fill, text)

        out: list[str] = []
        at = 0
        while (match := pattern.search(text, at)) is not None:
            start, end = match.span()
            low, high = match.span(value)
            hit = next((b for a, b in taken if a < high and low < b), None)
            step = max(hit, start + 1) if hit is not None else max(end, start + 1)
            out.append(text[at:step] if hit is not None else text[at:start] + fill(match) + text[end:step])
            at = step
        return "".join(out) + text[at:]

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
        if match[0].isdigit() and NOT_PHONE_BEFORE.search(match.string[max(0, match.start() - 40) : match.start()]):
            return match[0]
        return self.learn("phone", match[0]) if 10 <= len(digits) <= 15 else match[0]

    def token(self, match: re.Match[str]) -> str:
        return self.learn("secret", match[0]) if secret_like(match[0]) else match[0]

    def card(self, match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match[0])
        separated = digits != match[0]
        diners = len(digits) == 14 and digits[:2] in ("30", "36", "38", "39")
        fits = len(digits) in (15, 16) or diners or (separated and 13 <= len(digits) <= 19)
        return self.learn("card", digits) if fits and luhn(digits) else match[0]

    def kind_of(self, name: str) -> str | None:
        if POSTAL_KEYS.search(name):
            return "address"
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
        if (NAME_KEYS.search(name) or GENERIC_NAME_KEY.search(name)) and not NOT_NAME_KEYS.search(name):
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
                if isinstance(part, str) and shaped("name", part, f"{key}_name"):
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
        if isinstance(value, int) and not isinstance(value, bool) and 15 <= len(str(abs(value))) <= 16:
            return self.learn("card", str(value)) if luhn(str(value)) else value
        if isinstance(value, list):
            return [self.value(item, key, depth + 1) for item in value]
        if isinstance(value, dict):
            self.person(value, key)
            for k, v in value.items():
                self.keyed(k, v)
            house = self.house_keys(value)
            fixed = self.fixed_keys(value, key)
            return {
                self.key(k): self.learn(fixed.get(k, "address"), str(v))
                if k in house or k in fixed
                else self.value(v, k, depth + 1)
                for k, v in value.items()
            }
        return value

    def key(self, key: str) -> str:
        return key if IDENTIFIER.fullmatch(key) else self.text(key)

    def fixed_keys(self, record: dict[str, Json], parent: str) -> dict[str, str]:
        keys = {snake(k): k for k in record}
        fixed: dict[str, str] = {}
        if LOGIN_SIBLINGS & set(keys) and isinstance(record.get(keys.get("pass", "")), str):
            fixed[keys["pass"]] = "secret"
        if LOYALTY_PARENTS.search(snake(parent)):
            for raw_key, raw in record.items():
                if isinstance(raw, str | int) and not isinstance(raw, bool) and len(re.sub(r"\D", "", str(raw))) >= 6:
                    fixed[raw_key] = "id"
        if DOCUMENT_PARENTS.search(snake(parent)) or LOYALTY_PARENTS.search(snake(parent)):
            for field_name in DOCUMENT_FIELDS & set(keys):
                raw = record[keys[field_name]]
                if isinstance(raw, str | int) and not isinstance(raw, bool) and shaped("id", str(raw), "id"):
                    fixed[keys[field_name]] = "id"
        return fixed

    def house_keys(self, record: dict[str, Json]) -> set[str]:
        streets = [k for k in record if STREET_KEYS.search(snake(k))]
        if not streets:
            return set()
        return {
            k
            for k, v in record.items()
            if HOUSE_KEYS.fullmatch(snake(k))
            and isinstance(v, str | int)
            and not isinstance(v, bool)
            and re.fullmatch(r"\d{1,6}(?:-\d{1,6})?[A-Za-z]?", str(v).strip())
        }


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
