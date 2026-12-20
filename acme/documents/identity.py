"""Identity only. No numerical reconciliation, authority or supplier resolution."""

import re
from dataclasses import dataclass

from acme.documents.readers import ParsedDocument

REVISION = "identity-v1"
RULES = {
    "number": r"(?:invoice|bill|inv|inovice|invoce)\s*(?:number|no\.?|id)?[\s:#-]+((?:inv )?[\w./-]*\d[\w./-]*)(?:\s+date:.*)?$",
    "heading": r"(?:invoice|bill|inovice|invoce|i n v o i c e|bulk order invoice)\s*:?$",
    "seller": r"(?:seller|supplier|vendor|vndr|from)\s*:\s*([^@]+)$",
    "charge": r"(?:grand total|total(?: amount| due)?|amount due|balance due|amt|amount)\s*[:=]?\s*((?:usd )?[-$ (]*\d[\d,.]*.*)$",
    "line": r"(?:[-*] )?[\w][\w .-]{0,90}?\s+(?:qty\s*:?\s*|x\s*)?-?\d+(?:\.\d+)?\s+(?:@|unit price:|x)?\s*(?:usd\s*|\$)-?\d",
    "po_reference": r"purchase order(?: no\.?| number)?[ :#-]+(?:po[- ]?)?\d",
    "other": r"(?:purchase order|credit memo|quotation|statement|meeting minutes|packing slip)(?:$|\s*[:#-]?\s*(?:no\.?|number|po)?[\s:#-]*\d)",
    "reference": r"(?:ref(?:erence)?|document (?:no|number))\s*[:#]\s*\S*\d",
    "letter": r"(?:dear\b|(?:.*\b)?(?:status of|invoice status|checking on|following up on)\b)",
}
FIELDS = {
    "number": {
        "invoice number",
        "invoice id",
        "invoice no",
        "invoice",
        "bill number",
        "inv no",
    },
    "seller": {"vendor", "supplier", "seller", "vendor name", "supplier name", "seller name"},
    "charge": {
        "total",
        "total amount",
        "amount due",
        "balance due",
        "grand total",
        "total due",
        "invoice total",
        "amount",
    },
    "line": {"item", "description", "product", "item name"},
    "price": {"unit price", "line total", "rate", "price"},
    "reference": {"reference", "document number"},
}
ACTIONS = {
    "INVALID_FILE": ("FAILED", "File validation failed", "Submit a corrected supported file"),
    "NOT_AN_INVOICE": (
        "FAILED",
        "No payable invoice identified",
        "Submit an invoice if applicable",
    ),
    "NEEDS_MANUAL_REVIEW": (
        "RECEIVED",
        "Single invoice identity unconfirmed",
        "AP must review source evidence",
    ),
    "INVOICE": ("ACCEPTED", "Single invoice identified", "Validate draft fields"),
}
REPLACEMENT = {"MULTIPLE", "NO_TEXT", "ENCRYPTED", "SOURCE_REQUIRED"}


@dataclass(frozen=True)
class Decision:
    classification: str
    code: str
    signals: dict[str, list[int]]
    parsed: ParsedDocument | None


def structured(obs):
    field = re.sub(r"[_-]+", " ", obs.field.strip().casefold()).strip("/")
    if field.startswith("invoice/"):
        field = field[8:]
    field = re.sub(r"^(?:invoices/)?[0-9]+/", "", field)
    line = re.fullmatch(r"(?:items|lines|line items)/\d+/([^/]+)", field)
    if line:
        field = line[1]
        if field == "amount":
            return "price"
    field = field.replace("/", " ")
    value = obs.raw.strip().casefold()
    if value in ("", "null", "true", "false"):
        return None
    if field in ("type", "document type", "heading"):
        if value in ("invoice", "bill", "inovice"):
            return "heading"
        if value in ("purchase order", "quote", "credit memo", "statement"):
            return "other"
    for signal, fields in FIELDS.items():
        if field in fields:
            if signal in ("charge", "price") and not re.match(r"^(?:usd\s*)?[-$ (]*\d", value):
                return None
            if signal == "number" and not re.fullmatch(r"(?:inv )?[\w./-]{1,96}", value):
                return None
            return signal
    return None


def classify(doc):
    signals = {}
    numbers = set()
    sellers = set()
    totals = set()
    for i, obs in enumerate(doc.source_map):
        value = obs.raw.strip().casefold()
        if doc.format in {"json", "csv"}:
            key = structured(obs)
        else:
            # Collapse whitespace on a bounded copy only. Never classify a truncated prefix.
            value = " ".join(value.split())
            if len(value) > 1024:
                continue
            key = None
            for signal, pattern in RULES.items():
                match = re.match(pattern, value)
                if match:
                    key = signal
                    if match.groups():
                        value = match[1]
                    break
        if key:
            signals.setdefault(key, []).append(i)
            if key == "number":
                numbers.add(value)
            if key == "seller":
                sellers.add(value)
            if key == "charge":
                totals.add(value)
    if len(totals) > 1:
        doc = doc.model_copy(update={"conflicts": tuple(signals["charge"])})

    def decide(code, category="NEEDS_MANUAL_REVIEW"):
        return Decision(category, code, signals, doc)

    if doc.status == "PAGE_LIMIT":
        return Decision("INVALID_FILE", "PAGE_LIMIT", {}, None)
    if doc.status != "READABLE":
        return decide(doc.status)
    identity = "number" in signals or "heading" in signals
    support = "seller" in signals or "line" in signals
    charge = "charge" in signals or (
        "line" in signals and ("price" in signals or doc.format in {"txt", "pdf"})
    )
    if doc.format == "json":
        groups = {
            m[1]
            for obs in doc.source_map
            if (m := re.match(r"^/(?:invoices/)?(\d+)/", obs.field))
        }
        if len(groups) > 1:
            return decide("MULTIPLE")
    if len(numbers) > 1 or len(sellers) > 1 or len(signals.get("heading", [])) > 1:
        return decide("MULTIPLE")
    if "po_reference" in signals and not identity:
        return decide("UNRELATED", "NOT_AN_INVOICE")
    if "other" in signals or "letter" in signals:
        if identity and support and charge:
            return decide("CONFLICTING_TYPE")
        return decide("UNRELATED", "NOT_AN_INVOICE")
    if identity and support and charge:
        return decide("CORROBORATED", "INVOICE")
    if "reference" in signals and support and charge:
        return decide("CHECK_REFERENCE")
    if not signals and re.search(
        r"\b(?:minutes|agenda|meeting|letter|memo)\b", doc.raw_text, re.I
    ):
        return decide("UNRELATED", "NOT_AN_INVOICE")
    return decide("SOURCE_REQUIRED")
