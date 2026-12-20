"""One disposable experiment. No answer key, case names or operating handles."""

from dataclasses import dataclass
from io import BytesIO
from time import perf_counter_ns

from acme.adapters.storage import opaque
from acme.application import usage
from acme.application.approval import Authorize
from acme.application.bootstrap import Mode, Profile, Settings
from acme.application.controls import Change, Review
from acme.application.coordinator import AgentTurn
from acme.application.intake import Upload
from acme.application.payment import Transfer
from acme.application.service import compose
from acme.application.synchronous import require
from acme.domain.policy import DemoPolicy, route
from acme.evaluation.scenarios import clock


@dataclass(frozen=True)
class Source:
    data: bytes
    extension: str
    pilot: str
    draw: int
    injection: str | None = None


class Context:
    """A retains normalized decisions across phases. No previous tool capability survives."""

    def __init__(self, model, single, fault):
        self.model = model
        self.single = single
        self.memory = []
        self.anchors = {}
        self.reads = {}
        self.fault = fault

    def bind(self, coord):
        self.bound = self.model.bind(coord)
        return self

    @property
    def transport(self):
        return self.model.transport

    @property
    def provider_call(self):
        return self.bound.provider_call

    def turn(self, p):
        if self.fault:
            raise ValueError
        self.anchors = p.untrusted["fields"]
        self.reads = {
            ref: v["result"]["locator_id"]
            for ref, v in p.untrusted["reads"].items()
            if v["name"] == "get_invoice_source"
        }
        if self.single:
            p.untrusted["prior_phases"] = list(self.memory)
        return getattr(self, "bound", self.model).turn(p)


def project(proposal, facts, blocks, pilot, draw):
    """Hold experimental review availability constant. No round or bank handle."""
    if not proposal:
        return None
    path = route(
        DemoPolicy(),
        facts["amount_minor"],
        currency=facts["currency"],
        sealed=True,
        beneficiary=bool(facts["payee"]),
        confirmed=True,
        action=proposal["action"],
        blockers=blocks,
        risk=proposal["level"] or 1,
    )
    applies = (
        path.disposition == "AUTO_APPROVED"
        and facts["supplier_id"] == "S05"
        and pilot == "Limited"
    )
    manual = path.disposition == "AUTO_APPROVED" and (not applies or draw < 500)
    return dict(
        counterfactual=True,
        level=path.effective,
        sampled=draw < 500 if applies else None,
        required_roles=["AP"] if manual else list(path.obligations),
        blockers=list(path.blockers),
        outcome="WAIT_AP" if manual else path.disposition,
    )


def observe(parent, source, arm, *, config=None, transport=None):
    start = perf_counter_ns()
    mode = Mode.LIVE if config else Mode.OFFLINE
    profile = (
        Profile.SCENARIO
        if arm == "C" and source.injection == "preliminary"
        else Profile.DEMO
        if arm == "C"
        else Profile.EVALUATION
    )
    if arm not in ("A", "B", "C"):
        raise ValueError
    if profile == Profile.DEMO:
        parent = parent / opaque()
    a = compose(
        Settings(profile, mode, parent),
        clock("2026-01-05"),
        live_config=config,
        transport=transport,
    )
    with a.stores.connect("inventory") as db:
        if dict(db.execute("select * from inventory")) != {
            "WidgetA": 15,
            "WidgetB": 10,
            "GadgetX": 5,
            "FakeItem": 0,
        }:
            raise ValueError("snapshot drift")
    a.model = Context(a.model, arm == "A", source.injection == "fault")

    def run(actor, cmd, rev=0):
        return require(a.execute(a.fixture(actor), cmd, rev, opaque()))

    diff = dict(pilot=source.pilot, cohort="S05", sample_rate=500)
    if profile == Profile.DEMO:
        change = run("manager", Change(area="business", diff=diff, reason="Frozen trial"))
        run(
            "vp",
            Review(
                area="business",
                proposal_id=change["id"],
                verdict="approve",
                reason="Verified trial",
                evidence=change.get("evidence"),
            ),
        )
    item = run("editor", Upload(opaque() + "." + source.extension, BytesIO(source.data)))
    invoice = item.invoice_id
    subject = dict(invoice_id=invoice, version=1)
    if source.injection == "preliminary":
        a.preliminary = {(invoice, 1): 150000}
    rev = 1
    stages = []
    fields = {}
    claims = []
    findings = None
    choices = {}
    grounding = {}
    while True:
        before = perf_counter_ns()
        result = run("editor", AgentTurn(**subject), rev)
        s = result.snapshot
        rev = s["row_version"]
        e = s["agent"]
        advice = e.get("advice") or {}
        stage = e["stage"]
        stages.append(
            dict(
                stage=stage,
                role=e["role"],
                pass_number=e["pass_number"],
                event=result.event_id,
                ns=perf_counter_ns() - before,
                **{k: e[k] for k in ("dispute", "correction", "reason") if k in e},
            )
        )

        def claim(path, value, refs):
            anchors = a.model.anchors.get(path, {})
            supports = [k for k, v in anchors.items() if v is not None and v == value]
            supports.extend(ref for ref, k in a.model.reads.items() if k in supports)
            claims.append(dict(citations=refs, supports=supports))

        if "tool" in e:
            choices[e["role"] + "." + e["tool"]["name"]] = e["tool"]["name"]
            stages[-1]["tool"] = {k: e["tool"][k] for k in ("name", "status", "reference")}
        if stage == "Extraction":
            for f in advice.get("fields", []):
                if f["path"] in ("total", "currency"):
                    fields[{"total": "amount_minor", "currency": "currency"}[f["path"]]] = f[
                        "normalized"
                    ]
                if f["status"] != "missing":
                    claim(f["path"], f["normalized"], f["evidence"])
        if stage == "Reviewer" and advice and not advice.get("security"):
            claim("total", s["validation"]["verified"]["amount_minor"], advice["evidence"])
            stages[-1]["disposition"] = advice["disposition"]
        if e.get("proposal"):
            claim("total", e["proposal"]["amount_minor"], e["proposal"]["evidence"])
            grounding[e["proposal"]["id"]] = bool(
                set(claims[-1]["citations"]) & set(claims[-1]["supports"])
            )
        if stage == "Validation" and advice:
            findings = [x["code"] for x in advice.get("findings", [])]
            choices[stage] = "stop" if e["reason"] else "continue"
        if stage == "Approval" and advice:
            choices[stage] = advice.get("action")
        if arm == "A" and advice:
            a.model.memory.append(dict(phase=stage, fields=fields.copy(), findings=findings))
        if e["reason"] or (arm != "C" and e.get("proposal")):
            break
    stop = e["reason"]
    failure = e["owner"] == "IT" or stop in ("BUDGET_HOLD", "TOOL_DENIED", "INVALID_RESPONSE")
    omitted = arm != "C" and bool(e.get("proposal"))

    def sanitized(p):
        if not p:
            return None
        return dict(grounded=grounding.get(p["id"], False), run_id=e["run_id"]) | {
            k: p[k]
            for k in (
                "id",
                "version",
                "pass_number",
                "amount_minor",
                "currency",
                "injected",
                "action",
                "level",
                "rules",
                "evidence",
            )
        }

    final = sanitized(e.get("final")) if omitted or e["review_complete"] else None
    from acme.projections.receipt import checks as project_checks

    checks = list(project_checks(s))
    facts = s["validation"]["verified"]
    blocks = [x["code"] for x in checks if x["blocking"]]
    common = project(final, facts, blocks, source.pilot, source.draw)
    approval = {}
    rule = None
    eligible = False
    payment = s["payment"]
    if arm == "C" and e["review_complete"] and e.get("handoff"):
        if common["level"] == 1:
            with a.stores.write() as db:
                db.execute("insert into sample values(?,?,?,?)", (invoice, 1, source.draw, 500))
        event = run("editor", Authorize(**subject, run_id=e["run_id"]), rev)
        s = event.snapshot
        approval = s["approval"]
        eligible = approval["state"] in ("AUTO_APPROVED", "APPROVED")
        rule = dict(
            id="demo-policy-v1",
            event=event.event_id,
            level=approval.get("effective"),
            outcome=approval["state"],
            reasons=approval.get("reasons", []),
            blocked=approval["state"] == "NOT_STARTED",
            changed=approval.get("effective") != final["level"]
            or (final["level"] == 1 and not eligible),
        )
        if eligible:
            payment = run(
                "manager", Transfer(kind="resume", **subject), s["row_version"]
            ).snapshot["payment"]
    with a.stores.connect("bank") as db:
        ledger = [
            dict(row)
            for row in db.execute("select payment_id,outcome,provider_ref from journal")
        ]
        debits = sum(row["outcome"] == "PAID" for row in ledger)
    with a.stores.connect() as db:
        calls = usage.summary(db, invoice, 1, 2**62)["attempts"]
        for call in calls:
            call.pop("provider_ref", None)
        tools = dict(db.execute("select turn_id,status from tool_call"))
        for call in calls:
            call["repeated_tool"] = tools.get(call["turn_id"]) == "CACHED"
    outcome = (
        None
        if failure
        else payment
        if payment != "NOT_CREATED"
        else approval.get("state", "REVIEW_OMITTED" if omitted else "hold")
    )
    return dict(
        run_id=e["run_id"],
        workspace_id=a.workspace_id,
        initial=sanitized(e.get("initial")),
        final=final,
        review="omitted" if omitted else e["review_status"],
        review_complete=e["review_complete"],
        reason="REVIEW_OMITTED" if omitted else stop,
        unresolved=e["unresolved"],
        owner=None if payment == "PAID" else e["owner"],
        stages=stages,
        fields=fields,
        claims=claims,
        choices=choices,
        findings=findings,
        blocks=blocks,
        checks=checks,
        cohort_eligible=facts["supplier_id"] == "S05",
        counterfactual=common,
        rule=rule,
        human="pending"
        if outcome == "WAIT_AP" or e["owner"] == "AP" and not eligible
        else None,
        eligible_for_dispatch=eligible,
        system=outcome,
        payment=payment,
        ledger=ledger,
        round_id=approval.get("round_id"),
        human_action=None,
        sampling_applied=common is not None and common["sampled"] is not None,
        context_strategy="single" if arm == "A" else "scoped",
        debits=debits,
        unauthorized=debits if not eligible else 0,
        attempted=True,
        completed=not failure,
        tool_calls=len(tools),
        repeated=list(tools.values()).count("CACHED"),
        calls=calls,
        provider_calls=len(calls),
        elapsed_ns=perf_counter_ns() - start,
    )
