"""Version-specific evidence and current actor's next step."""

import io
import json
import re
from threading import Lock

from acme.application.approval import decisions, latest
from acme.application.intake import MissingSource, read_source, verify_original
from acme.application.service import allowed, error, project
from acme.application.verification import history, instant

render_lock = Lock()


def rectangle(observation, box):
    left, t, r, b = observation.crop
    x, y, u, v = box.bounds
    if not left <= x < u <= r or not t <= y < v <= b:
        return None
    return [
        (x - left) / (r - left),
        (y - t) / (b - t),
        (u - left) / (r - left),
        (v - t) / (b - t),
    ]


def source(db, s, f, selected=None):
    doc = f["document_id"]
    verify_original(db, s.app.root, doc)
    parsed = read_source(db, doc)
    anchors = {
        json.dumps(json.loads(r[1]), sort_keys=True): r[0]
        for r in db.execute(
            "select evidence_id,locator from evidence where invoice_id=? and version=? and prior_id is null order by rowid",
            (f["invoice_id"], f["version"]),
        )
    }
    if selected:
        anchor = db.execute(
            "select locator from evidence where evidence_id=? and invoice_id=? and version=?",
            (selected, f["invoice_id"], f["version"]),
        ).fetchone()
        if anchor:
            anchors[json.dumps(json.loads(anchor[0]), sort_keys=True)] = selected
    fields = {}
    if "validation" in f:
        obs = f["validation"]["observations"]
        for n, group in enumerate([obs["header"], *obs["lines"]]):
            for name, values in group.items():
                for val in values:
                    fields.setdefault(val["index"], []).append(
                        ((f"Line {n} " if n else "") + name, val["raw"])
                    )
    rows = []
    for n, o in enumerate(parsed.source_map):
        loc = o.locator.model_dump(mode="json")
        preview = f"preview_{f['invoice_id']}_{f['version']}_{n}"
        key = (
            preview
            if selected == preview
            else anchors.get(json.dumps(loc, sort_keys=True), preview)
        )
        for name, value in fields.get(n, [(o.field or f"Source {n + 1}", o.raw)]):
            box = None
            if loc["kind"] == "PDF" and o.crop:
                words = [
                    w for w, text in zip(o.words, o.word_text, strict=True) if text == value
                ]
                if len(words) == 1 or value == o.raw:
                    box = rectangle(o, words[0] if len(words) == 1 else o.locator)
                elif value and o.raw.count(value) == 1:
                    from acme.domain.records import Box

                    parts = value.split()
                    for j in range(len(o.words)):
                        if list(o.word_text[j : j + len(parts)]) == parts:
                            bounds = [w.bounds for w in o.words[j : j + len(parts)]]
                            if bounds:
                                x, y, r, b = zip(*bounds, strict=True)
                                box = rectangle(
                                    o,
                                    Box(
                                        **(loc | dict(bounds=(min(x), min(y), max(r), max(b))))
                                    ),
                                )
                            break
            start = o.raw.find(value)
            if loc["kind"] == "TXT" and value and start >= 0 and o.raw.count(value) == 1:
                loc = loc | dict(start=start, end=start + len(value))
            rows.append(
                dict(
                    id=key,
                    index=n,
                    name=name,
                    value=value,
                    raw=o.raw,
                    locator=loc,
                    box=box,
                    start=start if o.raw.count(value) == 1 and value else -1,
                )
            )
    return rows


def eligible(db, actor, now, sub):
    r = latest(db, sub)
    if r and r["state"] in ("WAIT_AP", "WAIT_VP"):
        step = r["state"][5:]
        if all(
            allowed(db, actor, c, sub[0], now)
            for c in ("read", "evidence", "approve_" + step.lower())
        ) and actor not in [d["actor_id"] for d in decisions(db, r["round_id"])]:
            return step


def browse(s, actor, scope, q, cid):
    with s.stores.connect() as db, db:
        db.execute("begin")
        now = s._now()
        if q["kind"] == "approvals":
            if not any(
                allowed(db, actor, cap, scope_id, now)
                for cap, scope_id in db.execute(
                    "select capability,scope from grant_record where actor_id=? and capability in ('approve_ap','approve_vp')",
                    (actor,),
                )
            ):
                return error("DENIED", cid)
            items = []
            for row in db.execute("""select invoice_id,version,invoice_number,amount_minor,due_date from invoice join invoice_version using(invoice_id)
              where version=current_version and workflow='AWAITING_AUTHORIZATION' order by due_date,invoice_id"""):
                sub = tuple(row[:2])
                if step := eligible(db, actor, now, sub):
                    items.append(
                        dict(
                            row, step=step, route=json.loads(latest(db, sub)["bundle"])["route"]
                        )
                    )
            return dict(items=items, total=len(items))
        eid = None
        if q["kind"] == "evidence":
            eid = scope
            row = db.execute(
                "select invoice_id,version from evidence where evidence_id=?", (eid,)
            ).fetchone()
            if not row:
                preview = re.fullmatch(
                    r"preview_([0-9a-f]{32})_([0-9]{1,18})_([0-9]{1,5})", eid
                )
                if not preview:
                    return error("MISSING", cid)
                scope, v = preview[1], int(preview[2])
            else:
                scope, v = row
        else:
            v = q["version"]
        if type(v) is not int or not 0 < v < 2**63:
            return error("INVALID", cid)
        if not all(allowed(db, actor, c, scope, now) for c in ("read", "evidence")):
            return error("DENIED", cid)
        sub = (scope, v)
        pin = q.get("pin")
        if pin and sub != (pin["invoice"], pin["version"]):
            return error("MISSING", cid)
        event = db.execute(
            "select after_ref,event_id from audit_event where invoice_id=? and version=? and event_id<=? order by event_id desc limit 1",
            (*sub, pin["cutoff"] if pin else 2**63 - 1),
        ).fetchone()
        if not event:
            return error("MISSING", cid)
        f = project(db, actor, now, *event).snapshot
        if pin and (
            event[1] != pin["cutoff"]
            or pin["run_id"]
            != (
                f.get("agent", {}).get("run_id")
                or db.execute(
                    "select run_id from audit_event where event_id=?", (event[1],)
                ).fetchone()[0]
            )
        ):
            return error("MISSING", cid)
        try:
            rows = source(db, s, f, eid)
        except MissingSource:
            return error("SOURCE_MISSING", cid)
        if eid:
            row = next(
                (r for r in rows if r["id"] == eid and (not pin or r["name"] == pin["field"])),
                None,
            )
            if not row:
                return error("MISSING", cid)
            if not q.get("image"):
                return row | dict(invoice_id=scope, version=v)
            if row["locator"]["kind"] != "PDF":
                return error("INVALID", cid)
            import pypdfium2 as pdf

            key = db.execute(
                "select storage_key from document where document_id=?", (f["document_id"],)
            ).fetchone()[0]
            with (
                render_lock,
                pdf.PdfDocument((s.app.root / "originals" / key).read_bytes()) as doc,
            ):
                page = doc[row["locator"]["page"] - 1]
                out = io.BytesIO()
                page.render(scale=min(2, 2000 / max(page.get_size()))).to_pil().save(
                    out, format="PNG"
                )
                return out.getvalue()
        entries = history(db, sub)
        if v > 1:
            f["edit"] = next(
                (
                    e
                    for e in reversed(history(db, (scope, v - 1)))
                    if e["kind"] == "edit_amount"
                ),
                None,
            )
        case = next((e for e in reversed(entries) if e["kind"] == "verification"), None)
        task = db.execute(
            "select * from task where subject=? and version=? and closed is null order by kind desc limit 1",
            sub,
        ).fetchone()
        logs = [
            json.loads(r[0])
            for r in db.execute(
                """select facts from audit_event a join snapshot s on s.ref=a.after_ref join task t on t.task_id=a.subject where a.entity='task' and t.subject=? and t.version=? order by event_id""",
                sub,
            )
        ]
        if case:
            case["days"] = (instant(now) - instant(case["recorded"])).days
            case["contacts"] = sum(
                e.get("action") == "follow_up"
                and e.get("case_id") == case["id"]
                and e["party"] == case["party"]
                for e in logs
            )
        current = bool(
            db.execute(
                "select 1 from invoice where invoice_id=? and current_version=?", sub
            ).fetchone()
        )
        return dict(
            rows=rows,
            f=f,
            entries=entries,
            case=case,
            task=dict(task) if task else None,
            logs=logs,
            now=now,
            step=eligible(db, actor, now, sub) if current else None,
            caps=[
                c
                for c in ("verify", "edit", "exception", "contact")
                if current and allowed(db, actor, c, scope, now)
            ],
            findings=[
                dict(r)
                for r in db.execute(
                    "select * from finding where invoice_id=? and version=? and active and blocking",
                    sub,
                )
            ],
        )
