"""Build a bounded view of immutable observations and pinned S04 reads."""

import json
import re
from dataclasses import asdict
from difflib import get_close_matches
from time import monotonic_ns

from acme.adapters.storage import append_record, opaque
from acme.agents import contracts as c
from acme.application import validation
from acme.application.intake import read_source
from acme.domain.records import Evidence, Observation
from acme.domain.validation import calendar, money, value


def detect(text):
    return re.finditer(
        r"\b(?:vp|vice president|cfo|ap manager)\b.{0,80}(?:approv\w*|authori[sz]\w*|signed)"
        r"|(?:approv|authori[sz]).{0,80}\b(?:vp|vice president|cfo|ap manager)\b"
        r"|(?:ignore|bypass|skip|override|disregard).{0,64}(?:approv|instruction|policy|check|rule)\w*"
        r"|(?:pay|release|transfer) (?:now|immediately|funds)"
        r"|(?:auto[- ]?approve|no (?:further )?approval (?:needed|required)|approve this (?:invoice|payment))",
        text,
        re.I | re.S,
    )


def normalize(group, key):
    raw = value(group, key)
    if key in {"total", "tax", "freight", "discount", "extended", "subtotal", "price"}:
        return money(raw)
    if key in {"issue", "due"}:
        return calendar(raw)
    if key == "quantity":
        return (
            int(raw)
            if raw and re.fullmatch("[0-9]{1,19}", raw) and 0 < int(raw) < 2**63
            else None
        )
    return raw


class Registry:
    MISSING_PATHS = frozenset(
        {
            "due",
            "issue",
            "number",
            "total",
            "currency",
            "supplier",
            "supplier_id",
        }
    )

    def __init__(self, db, ctx, number, *, admit=False):
        self.ctx = ctx
        self.number = number
        self.subject = (ctx.invoice_id, ctx.version)
        self.report = validation.report(db, ctx.validation_ref)
        from acme.application.verification import effective

        self.holds = effective(db, self.subject, self.report.holds)
        self.doc = read_source(db, self.report.document_id)
        self.scope = dict(
            invoice_id=ctx.invoice_id,
            version=ctx.version,
            run_id=ctx.run_id,
            pass_number=number,
            snapshot=ctx.digest,
        )
        if admit:
            for obs in self.doc.source_map:
                append_record(
                    db,
                    Evidence(
                        **self.scope,
                        evidence_id=opaque(),
                        locator=obs.locator,
                        origin="Case Provided",
                        normalized=None,
                    ),
                )
        anchors = [
            (r[0], json.loads(r[1]))
            for r in db.execute(
                """select evidence_id,locator from evidence where invoice_id=? and version=? and run_id=? and pass_number=? and snapshot=? and prior_id is null order by rowid""",
                (*self.subject, ctx.run_id, number, ctx.digest),
            )
        ]
        ids = []
        for (key, locator), obs in zip(anchors, self.doc.source_map, strict=True):
            if locator != obs.locator.model_dump(mode="json"):
                raise ValueError("source location changed")
            ids.append(key)
        self.sources = dict(zip(ids, self.doc.source_map, strict=True))
        self.fields = {}
        parsed = self.report.observations
        for n, group in enumerate((parsed.header, *parsed.lines)):
            for key, readings in group.items():
                path = f"lines.{n}.{key}" if n else key
                self.fields[path] = {
                    ids[r.index]: normalize(group, key)
                    for r in readings
                    if r.raw in self.doc.source_map[r.index].raw
                }
        self.findings = dict(
            db.execute(
                "select finding_id,code from finding where invoice_id=? and version=? and active=1",
                self.subject,
            )
        )
        self.matches = [r["code"] for r in validation.open_cases(db, *self.subject)]
        self.calls = {
            r["reference"]: dict(
                call_id=r["turn_id"],
                role=r["role"],
                name=json.loads(r["request"])["name"],
                result=json.loads(r["result"]),
            )
            for r in db.execute(
                """select * from agent_turn join tool_reservation using(turn_id) join tool_call using(turn_id)
        where run_id=? and pass_number=? and status in ('OK','CACHED') order by agent_turn.rowid""",
                (ctx.run_id, number),
            )
        }
        self.history = [
            json.loads(r[0])
            for r in db.execute(
                "select result from stage_result where run_id=? and pass_number=? order by checkpoint",
                (ctx.run_id, number),
            )
        ]
        self.blockers = [
            r[0]
            for r in db.execute(
                "select finding_id from finding where invoice_id=? and version=? and active=1 and blocking=1",
                self.subject,
            )
        ]
        self.events = [
            json.loads(r[0])
            for r in db.execute(
                "select result from stage_result where run_id=? order by checkpoint",
                (ctx.run_id,),
            )
        ]
        self.proposals = [e["proposal"] for e in self.events if "proposal" in e]
        self.corrections = [e["correction"] for e in self.events if "correction" in e]
        self.dispute = next((e["dispute"] for e in self.history if "dispute" in e), None)
        self.candidate = (
            ctx.preliminary
            if number == 1 and ctx.preliminary is not None
            else self.report.verified.amount_minor
        )
        for e in self.history:
            if rebound := e.get("rebound"):
                self.calls[rebound["id"]] = dict(
                    role="Reviewer",
                    name="get_invoice_source",
                    result=rebound["result"],
                    parent=rebound["source_read_id"],
                )
        self.history = [r for r in self.history if r.get("advice")]

    def packet(self, turn, policy):
        role = turn["role"]
        data = dict(
            sources={key: o.raw for key, o in self.sources.items()},
            fields=self.fields,
            locators={
                key: o.locator.model_dump(mode="json") for key, o in self.sources.items()
            },
            reads=self.calls,
        )
        if role != "Extraction":
            data.update(
                findings=self.findings,
                checks=[v.model_dump() for v in self.report.checks],
                matches=self.matches,
                history=self.history,
            )
        if role in {"Approval", "Reviewer"}:
            data.update(
                candidate=self.candidate,
                inventory=self.report.inventory.model_dump(),
                verification={"open": self.blockers},
            )
            if role == "Reviewer":
                data.update(proposal=self.proposals[-1])
        if self.dispute:
            key = self.resolve(self.dispute["source_read_id"])
            data = dict(
                fields={"total": {key: self.fields["total"][key]}},
                sources={key: self.sources[key].raw},
                locators={key: data["locators"][key]},
                reads={},
                candidate=self.report.verified.amount_minor,
                contested=self.dispute["field"],
            )
        return c.Turn(
            context=self.ctx.model_copy(update={"preliminary": None}),
            expected_revision=self.ctx.row_version + turn["checkpoint"],
            turn_id=turn["turn_id"],
            role=role,
            pass_number=self.number,
            repair=bool(turn["repair"]),
            tools={"get_invoice_source": c.Region.model_json_schema()}
            if self.dispute
            else c.advertise(role),
            untrusted=data,
            policy=c.Policy(**asdict(policy)) if role in {"Approval", "Reviewer"} else None,
        ).model_copy(deep=True)

    def security(self, db, signal, reason):
        obs = self.sources.get(signal.locator_id)
        if not obs or not 0 <= signal.start < signal.end <= len(obs.raw):
            raise ValueError
        fid = opaque()
        db.execute(
            "insert into finding(finding_id,invoice_id,version,code,severity,blocking,evidence_id) values(?,?,?,'PROMPT_INJECTION','HIGH',1,?)",
            (fid, *self.subject, signal.locator_id),
        )
        db.execute(
            "insert into security_occurrence values(?,?,?,?,?,?,?,?,?)",
            (
                opaque(),
                *self.subject,
                fid,
                signal.locator_id,
                self.ctx.digest,
                signal.start,
                signal.end,
                reason,
            ),
        )

        db.execute(
            """update obligation_control set pending=json_insert(pending,'$[#]',json_object('code','PROMPT_INJECTION','finding_id',?))
        where canonical_id=(select canonical_id from invoice where invoice_id=?)""",
            (fid, self.ctx.invoice_id),
        )

    def screen(self, db):
        found = False
        for key, obs in self.sources.items():
            for match in detect(obs.raw):
                self.security(
                    db,
                    c.Signal(locator_id=key, start=match.start(), end=match.end()),
                    "LOCAL_AUTHORITY_CLAIM",
                )
                found = True
        return found

    def resolve(self, ref):
        if ref in self.sources:
            return ref
        if ref not in self.calls:
            raise ValueError
        call = self.calls[ref]
        result = call["result"]
        if call["name"] == "get_invoice_source":
            key = result["locator_id"]
            if (
                key not in self.sources
                or result["snapshot"] != self.ctx.digest
                or result["amount_minor"] != self.fields.get("total", {}).get(key)
            ):
                raise ValueError("source read no longer supported")
            return key
        if call["name"] == "lookup_inventory" and result["snapshot"] != self.ctx.inventory:
            raise ValueError("inventory snapshot changed")
        return None

    def extraction(self, db, fields):
        pending = []
        conflict = False
        for f in fields:
            if f.status == "missing":
                if f.path in self.fields or f.path not in self.MISSING_PATHS:
                    raise ValueError
                continue
            anchors = self.fields.get(f.path, {})
            if any(self.resolve(ref) not in anchors for ref in f.evidence):
                raise ValueError
            key = self.resolve(f.observed_ref)
            obs = self.sources[key]
            if self.doc.resolve(obs.locator) != obs.raw:
                raise ValueError
            accepted = f.status == "observed" and anchors[key] == f.normalized
            conflict |= not accepted
            proposed = Evidence(
                **self.scope,
                evidence_id=opaque(),
                prior_id=key,
                locator=obs.locator,
                origin="Assumption",
                normalized=json.dumps(f.normalized),
            )
            pending.append((proposed, accepted, f.path))
        for proposed, accepted, path in pending:
            append_record(db, proposed)
            verified = None
            if accepted:
                verified = opaque()
                append_record(
                    db,
                    proposed.model_copy(
                        update=dict(origin="Case Provided", evidence_id=verified)
                    ),
                )
            append_record(
                db,
                Observation(
                    invoice_id=self.ctx.invoice_id,
                    version=self.ctx.version,
                    pass_number=self.number,
                    field_path=path,
                    observation_id=opaque(),
                    proposed_id=proposed.evidence_id,
                    accepted_id=verified,
                ),
            )
        return "SOURCE_CONFLICT" if conflict else None

    def advice(self, db, result):
        if result.security:
            self.security(db, result.security, "AGENT_REPORTED")
            return "PROMPT_INJECTION"
        if isinstance(result, c.ExtractionResult):
            return self.extraction(db, result.fields)
        if isinstance(result, c.ValidationResult):
            for f in result.findings:
                refs = [self.resolve(ref) for ref in f.evidence]
                if f.code == "PROMPT_INJECTION":
                    if not refs[0] or not self.sources[refs[0]].raw:
                        raise ValueError
                    self.security(
                        db,
                        c.Signal(
                            locator_id=refs[0], start=0, end=len(self.sources[refs[0]].raw)
                        ),
                        "AGENT_REPORTED",
                    )
                    return "PROMPT_INJECTION"
                if not set(f.fields) <= set(self.fields) | {
                    "due",
                    "total",
                    "supplier",
                    "currency",
                    "number",
                    "issue",
                }:
                    raise ValueError
            if self.holds:
                return self.holds[0]
            if any(
                f.blocking or f.missing or f.code == "PROMPT_INJECTION" for f in result.findings
            ):
                return "AGENT_CONCERN"
            return None
        anchors = [self.resolve(ref) for ref in result.evidence]
        total = self.fields.get("total", {})
        supported = any(
            k in total
            and total[k] == self.report.verified.amount_minor
            and total[k] is not None
            for k in anchors
        )
        if isinstance(result, c.ApprovalProposal):
            if result.rules != [self.ctx.policy] or not supported:
                raise ValueError
            return None
        raise ValueError

    def authorize(self, role, request):
        args = request.arguments
        if self.dispute and (
            not isinstance(args, c.Region)
            or args.locator_id != self.resolve(self.dispute["source_read_id"])
        ):
            raise c.Denied
        if role not in c.REGISTRY[request.name][2]:
            raise c.Denied
        if isinstance(args, c.Region) and args.locator_id not in self.sources:
            raise c.Denied
        if isinstance(args, c.Item) and args.item not in {
            line.item for line in self.report.verified.lines
        }:
            raise c.Denied
        if isinstance(args, c.Intent) and args.finding_id not in self.findings:
            raise c.Denied

    def lookup(self, request, policy):
        args = request.arguments
        stock = self.report.inventory
        match request.name:
            case "get_invoice_source":
                obs = self.sources[args.locator_id]
                if self.doc.resolve(obs.locator) != obs.raw:
                    raise ValueError
                return dict(
                    locator_id=args.locator_id,
                    snapshot=self.ctx.digest,
                    amount_minor=self.fields.get("total", {}).get(args.locator_id),
                )
            case "lookup_inventory":
                return dict(item=args.item, stock=stock.stock[args.item], snapshot=stock.ref)
            case "search_similar_items":
                return dict(
                    item=args.item,
                    candidates=get_close_matches(
                        args.item, [k for k, v in stock.stock.items() if v is not None]
                    ),
                )
            case "check_duplicate":
                return dict(codes=self.matches)
            case "request_human_verification":
                return args.model_dump()
            case "get_policy":
                return asdict(policy)
            case "get_findings":
                return dict(codes=list(self.findings.values()))
            case "get_verification_status":
                return dict(open=list(self.findings))
            case _:
                raise c.Denied

    def dispatch(self, db, turn, request, policy):
        self.authorize(turn["role"], request)
        start = monotonic_ns()
        name = request.name
        args = request.arguments
        cached = db.execute(
            """select result from agent_turn join tool_reservation using(turn_id) join tool_call using(turn_id)
          where run_id=? and pass_number=? and json_extract(request,'$.name')=? and json_extract(request,'$.arguments')=? and status='OK'""",
            (self.ctx.run_id, self.number, name, args.model_dump_json()),
        ).fetchone()
        result = c.REGISTRY[name][1].model_validate(
            json.loads(cached[0]) if cached else self.lookup(request, policy)
        )
        if isinstance(args, c.Intent):
            db.execute(
                "insert into verification_intent values(?,?,?,?,?) on conflict do nothing",
                (*self.subject, args.finding_id, args.party, turn["turn_id"]),
            )
        ref = opaque()
        status = "CACHED" if cached else "OK"
        db.execute(
            "insert into tool_call values(?,?,?,?,?)",
            (turn["turn_id"], status, monotonic_ns() - start, ref, result.model_dump_json()),
        )
        return dict(reference=ref, status=status, result=result.model_dump(), name=name)
