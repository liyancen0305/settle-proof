"""Map supported layouts to source-map indices. Never guess missing values."""

import re

from acme.documents.identity import FIELDS, RULES
from acme.domain.records import Record


class Reading(Record):
    raw: str
    index: int


class Fields(Record):
    header: dict[str, tuple[Reading, ...]]
    lines: tuple[dict[str, tuple[Reading, ...]], ...]


LABELS = {
    "number": FIELDS["number"],
    "supplier": FIELDS["seller"] | {"from", "vndr"},
    "supplier_id": {"supplier id", "vendor id"},
    "total": FIELDS["charge"] | {"amt"},
    "due": {"due", "due date", "due dt"},
    "issue": {"date", "issue date", "invoice date", "dt"},
    "currency": {"currency"},
    "beneficiary": {
        "beneficiary",
        "payee",
        "payee id",
        "account",
        "account ref",
        "bank account",
    },
    "item": FIELDS["line"],
    "quantity": {"qty", "quantity"},
    "price": {"unit price", "price", "rate"},
    "unit": {"unit", "uom", "units"},
    "tax": {"tax", "tax amount", "sales tax"},
    "freight": {"shipping", "freight"},
    "discount": {"discount", "discounts"},
    "subtotal": {"subtotal"},
    "extended": {"line total"},
}
NAMES = {label: key for key, labels in LABELS.items() for label in labels}


def extract(doc):
    header = {}
    rows = {}
    sequential = 0

    def put(key, value, index, row=None):
        group = header if row is None else rows.setdefault(row, {})
        group[key] = (*group.get(key, ()), Reading(raw=value, index=index))

    for i, o in enumerate(doc.source_map):
        s = o.raw.strip()
        if doc.format in ("csv", "json"):
            field = re.sub(r"[_-]+", " ", o.field.strip("/ ").lower())
            field = re.sub(r"^(?:invoice/|(?:invoices/)?[0-9]+/)", "", field)
            match = re.fullmatch(r"(?:line items|lines|items)/(\d+)/(.+)", field)
            if match:
                field = "extended" if match[2] == "amount" else match[2]
                rows.setdefault(match[1], {})
            field = re.sub(r"tax\s*\(.*\)", "tax", field.replace("/", " "))
            key = NAMES.get(field, field if field == "extended" else None)
            if not key or (doc.format == "csv" and (not s or s.endswith(":"))):
                continue
            row = None
            if key in ("item", "quantity", "price", "extended", "unit"):
                if match:
                    row = match[1]
                elif doc.format == "csv":
                    if o.locator.field.lower() == "value":
                        sequential += int(key == "item")
                        row = sequential
                    else:
                        row = o.locator.record
                else:
                    row = 0
            put(key, o.raw, i, row)
            continue
        if len(s) > 1024:
            put("unsupported", "long line", i)
            continue
        if re.match(r"^(item|description)\s+qty\s+(unit price|price|rate)\s+", s, re.I):
            continue
        parts = (
            re.split(r"\s+(?=(?:Date|Due):)", s, flags=re.I)
            if re.match(r"^(vendor|invoice):", s, re.I)
            else [s]
        )
        for part in parts:
            if m := re.fullmatch(RULES["number"], part, re.I):
                put("number", m[1], i)
                continue
            if m := re.fullmatch(r"(.{1,40}?)\s*[:=]\s*(.*)", part):
                label = re.sub(r"\s*\(.*\)$", "", m[1].lower())
                if key := NAMES.get(label):
                    if label != "from" or "@" not in m[2]:
                        put(key, m[2], i)
                    continue
            if m := re.fullmatch(RULES["charge"], part, re.I):
                put("total", m[1], i)
                continue
            m = re.fullmatch(
                r"(?:[-*] )?([\w][\w .()-]{0,90}?)\s+(?:qty\s*:?\s*|x)(\S+)(?:\s+(?:@|unit price:)?\s*(\S+)(?:\s+(?:each|ea))?)?",
                part,
                re.I,
            )
            if not m:
                m = re.fullmatch(
                    r"([\w][\w .()-]{0,90}?)\s+(\S+)\s+(\$\S+)\s+(\$\S+)(?:\s+.*)?", part
                )
            if m:
                for k, v in zip(
                    ("item", "quantity", "price", "extended")[: len(m.groups())],
                    m.groups(),
                    strict=True,
                ):
                    if v is not None:
                        put(k, v, i, i)
            elif re.search(r"\bqty\s*:?\s*[-+0-9]|\$\d", part, re.I):
                put("unsupported", part, i)
    return Fields(header=header, lines=tuple(rows.values()))
