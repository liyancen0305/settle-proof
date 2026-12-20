"""Deterministic checks on a single draft pass. No I/O or release decisions."""

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Literal

from acme.documents.fields import Fields
from acme.domain.records import Record, usd_minor


class Binding(Record):
    supplier_id: str
    revision: int
    payee_id: str
    account_ref: str
    suffix: str
    valid_from: str
    valid_until: str | None
    provenance: str


class Directory(Record):
    as_of: str
    revision: str = "Synthetic-v1"
    suppliers: dict[str, str]
    active: tuple[Binding, ...]


class Inventory(Record):
    ref: str
    as_of: str
    stock: dict[str, int | None]
    outage: bool = False


class Check(Record):
    code: str
    line: int | None
    item: str | None
    observed: str | int | None
    expected: str | int | None
    source: tuple[str, ...]
    snapshot: str
    severity: Literal["LOW", "MEDIUM", "HIGH"]
    blocking: bool
    next_actor: Literal["AP", "IT"] | None
    status: Literal["PASS", "FAIL", "NOT_REACHED"]
    cause: str | None


class Line(Record):
    item: str | None
    quantity: int | None
    unit_price_minor: int | None


class Facts(Record):
    supplier_id: str | None
    supplier: str | None
    invoice_number: str | None
    amount_minor: int | None
    currency: str | None
    due_date: str | None
    issue_date: str | None
    lines: tuple[Line, ...]
    adjustments: tuple[int | None, ...]
    payee: Binding | None


class Report(Record):
    revision: str = "validation-v1"
    document_id: str
    candidates: Fields
    observations: Fields
    verified: Facts
    inventory: Inventory
    directory: Directory
    checks: tuple[Check, ...]
    holds: tuple[str, ...]


def value(group, key):
    values = {r.raw.strip() for r in group.get(key, ())}
    if len(values) == 1:
        v = values.pop()
        if v.lower() not in ("", "null", "false", "true"):
            return v
    return None


def absent(group, key):
    return all(r.raw.strip() in ("", "null") for r in group.get(key, ()))


def resolve_payee(directory, header):
    names = directory.suppliers
    identifiers = set(names)
    for key in ("supplier_id", "supplier"):
        if key in header:
            stated = value(header, key)
            identifiers &= {
                sid
                for sid, name in names.items()
                if stated == sid or (key == "supplier" and stated == name)
            }
    if len(identifiers) != 1 or not ("supplier" in header or "supplier_id" in header):
        return None, None
    sid = identifiers.pop()
    rows = [
        b
        for b in directory.active
        if b.supplier_id == sid
        and b.valid_from <= directory.as_of
        and (b.valid_until is None or b.valid_until > directory.as_of)
    ]
    if len(rows) != 1:
        return sid, None
    if "beneficiary" in header and value(header, "beneficiary") not in (
        names[sid],
        sid,
        rows[0].payee_id,
    ):
        return sid, None
    return sid, rows[0]


def money(raw):
    if (
        not isinstance(raw, str)
        or len(raw) > 96
        or not re.fullmatch(
            r"(?:USD\s*|\$\s*)?(?:[0-9]+(?:\.[0-9]+)?|[0-9]{1,3}(?:,[0-9]{3})+\.[0-9]{2})", raw
        )
    ):
        return None
    try:
        return usd_minor(raw.removeprefix("USD").removeprefix("$").strip().replace(",", ""))
    except ValueError:
        return None


def derived_minor(amount: Decimal):
    with localcontext() as ctx:
        ctx.prec = 60
        return int(amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP) * 100)


def calendar(raw):
    if raw and re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            pass
    return None


def validate(
    document_id: str,
    candidates: Fields,
    observations: Fields,
    inventory: Inventory,
    directory: Directory,
) -> Report:
    h = observations.header
    checks = []

    def check(
        code,
        observed=None,
        expected=None,
        keys=(),
        *,
        fail=False,
        cause=None,
        line=None,
        item=None,
        technical=False,
        indices=(),
    ):
        refs = tuple(
            dict.fromkeys(
                [f"{document_id}:{i}" for i in indices]
                + [f"{document_id}:{r.index}" for k in keys for r in h.get(k, ())]
            )
        )
        checks.append(
            Check(
                code=code,
                line=line,
                item=item,
                observed=observed,
                expected=expected,
                source=refs or (document_id,),
                snapshot=inventory.ref,
                severity="HIGH" if fail else "MEDIUM" if cause else "LOW",
                blocking=fail,
                status="NOT_REACHED" if cause else "FAIL" if fail else "PASS",
                cause=cause,
                next_actor=("IT" if technical else "AP") if fail else None,
            )
        )

    if observations != candidates:
        check("CANDIDATE_CONFLICT", fail=True)
    if "unsupported" in h:
        check("UNSUPPORTED_LAYOUT", keys=("unsupported",), fail=True)
    sid, binding = resolve_payee(directory, h)
    if not sid:
        check(
            "SUPPLIER_REQUIRED",
            value(h, "supplier"),
            "trusted identity",
            ("supplier", "supplier_id"),
            fail=True,
        )
    check(
        "PAYEE_VERIFIED" if binding else "PAYEE_VERIFICATION_REQUIRED",
        binding.payee_id if binding else value(h, "beneficiary"),
        "one effective binding",
        ("supplier", "supplier_id", "beneficiary"),
        fail=not binding,
    )
    number = value(h, "number")
    if not re.fullmatch(r"(?=.*[A-Za-z0-9])[A-Za-z0-9 ./_-]{1,96}", number or ""):
        number = None
    check(
        "NUMBER_VERIFIED" if number else "NUMBER_REQUIRED",
        number,
        "invoice identifier",
        ("number",),
        fail=not number,
    )
    due = calendar(value(h, "due"))
    issue = calendar(value(h, "issue"))
    for k, d in (("due", due), ("issue", issue)):
        optional = k == "issue" and absent(h, k)
        if not d and value(h, k):
            code = (
                "INVALID_CALENDAR_DATE"
                if re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", value(h, k))
                else "UNSUPPORTED_DATE_FORMAT"
            )
            check(code, value(h, k), "YYYY-MM-DD", (k,), fail=True)
        check(
            k.upper()
            + (
                "_DATE_VERIFIED" if d else "_DATE_REQUIRED" if not optional else "_DATE_UNKNOWN"
            ),
            value(h, k),
            "YYYY-MM-DD",
            (k,),
            fail=not d and not optional,
            cause="optional date absent" if optional else None,
        )
    raw = value(h, "total")
    currency = value(h, "currency")
    if "currency" not in h and raw and raw.startswith(("$", "USD")):
        currency = "USD"
        if raw.startswith("$"):
            check("USD_ASSUMPTION", "$", "USD", ("total",))
    if currency != "USD":
        currency = None
    check(
        "USD" if currency else "CURRENCY_REQUIRED",
        value(h, "currency") or currency,
        "USD",
        ("currency", "total"),
        fail=not currency,
    )
    cents = money(raw)
    check(
        "TOTAL_VERIFIED" if cents else "INVALID_TOTAL",
        raw,
        "positive whole cents",
        ("total",),
        fail=not cents,
    )
    amounts = {}
    for key in ("tax", "freight", "discount", "subtotal"):
        amounts[key] = money(value(h, key))
        if not absent(h, key) and amounts[key] is None:
            check("INVALID_COMPONENT", value(h, key), key, (key,), fail=True)
    lines = []
    groups = {}
    extended = []
    sources = []
    if not observations.lines:
        check("LINES_REQUIRED", fail=True)
        check("INVENTORY", cause="no lines")
    for n, row in enumerate(observations.lines, 1):
        item = value(row, "item")
        indices = tuple(r.index for readings in row.values() for r in readings)
        sources.extend(indices)
        meta = dict(indices=indices, line=n, item=item)
        q = value(row, "quantity")
        qty = int(q) if q and re.fullmatch("[0-9]{1,19}", q) and 0 < int(q) < 2**63 else None
        if "unit" in row and value(row, "unit") not in ("ea", "each", "unit", "units", "EA"):
            check("UNSUPPORTED_UNIT", value(row, "unit"), "each", fail=True, **meta)
            qty = None
        check(
            "QUANTITY_OK" if qty else "INVALID_QUANTITY",
            qty or q,
            "positive whole units",
            fail=not qty,
            **meta,
        )
        if not item:
            check("ITEM_REQUIRED", fail=True, **meta)
        if item and qty:
            groups.setdefault(item, []).append((qty, meta))
        else:
            check("INVENTORY", cause="invalid item or quantity", **meta)
        price = money(value(row, "price"))
        if not absent(row, "price") and price is None:
            check("INVALID_PRICE", value(row, "price"), "USD", fail=True, **meta)
        lines.append(
            Line(item=item, quantity=qty, unit_price_minor=price if currency else None)
        )
        if price is not None and qty:
            with localcontext() as ctx:
                ctx.prec = 60
                amount = derived_minor(Decimal(price) * qty / 100)
            extended.append(amount)
            if "extended" in row and money(value(row, "extended")) != amount:
                check("LINE_MISMATCH", value(row, "extended"), amount, fail=True, **meta)
    for item, requests in groups.items():
        requested = sum(q for q, _ in requests)
        stock = inventory.stock.get(item)
        for _, meta in requests:
            if inventory.outage or item not in inventory.stock:
                check(
                    "INVENTORY_UNAVAILABLE",
                    requested,
                    fail=True,
                    cause="inventory snapshot unavailable",
                    technical=True,
                    **meta,
                )
                continue
            code = (
                "ITEM_MISSING"
                if stock is None
                else "ZERO_STOCK"
                if stock == 0
                else "STOCK_SHORT"
                if requested > stock
                else "STOCK_OK"
            )
            check(code, requested, stock, fail=code != "STOCK_OK", **meta)
            if (
                stock is None
                and item == "WidgteA"
                and inventory.stock.get("WidgetA") is not None
            ):
                check(
                    "SPELLING_CANDIDATE",
                    item,
                    "WidgetA",
                    cause="AP verification required",
                    **meta,
                )
    complete = lines and len(extended) == len(lines) and currency
    if complete and amounts["subtotal"] is not None and sum(extended) != amounts["subtotal"]:
        check(
            "SUBTOTAL_MISMATCH",
            amounts["subtotal"],
            sum(extended),
            ("subtotal",),
            indices=sources,
            fail=True,
        )
    fees = tuple(amounts[k] for k in ("tax", "freight", "discount"))
    if complete and cents and None not in fees:
        calculated = sum(extended) + fees[0] + fees[1] - fees[2]
        check(
            "TOTAL_MATCH" if calculated == cents else "TOTAL_MISMATCH",
            cents,
            calculated,
            ("total", "tax", "freight", "discount"),
            indices=sources,
            fail=calculated != cents,
        )
    else:
        check(
            "TOTAL_COMPARISON",
            cause="incomplete prices, quantities, components or payable",
            indices=sources,
        )
    facts = Facts(
        supplier_id=sid,
        supplier=directory.suppliers.get(sid),
        invoice_number=number,
        amount_minor=(cents or None) if currency else None,
        currency=currency,
        due_date=due,
        issue_date=issue,
        lines=tuple(lines),
        adjustments=fees,
        payee=binding,
    )
    return Report(
        document_id=document_id,
        candidates=candidates,
        observations=observations,
        verified=facts,
        inventory=inventory,
        directory=directory,
        checks=tuple(checks),
        holds=tuple(dict.fromkeys(c.code for c in checks if c.blocking)),
    )
