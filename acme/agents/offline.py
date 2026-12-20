"""Simulated role responses. No access to storage, identity or scoring labels."""

from dataclasses import asdict

from acme.agents import contracts as c
from acme.domain.policy import DemoPolicy, minimum_tier


def request(name, **arguments):
    return c.ToolRequest(
        kind="tool", name=name, arguments=arguments, reason_code="verify_source"
    )


def extract(data):
    fields = []
    for path, anchors in data["fields"].items():
        if anchors:
            ref, value = next(iter(anchors.items()))
            fields.append(
                c.FieldClaim(
                    path=path,
                    observed_ref=ref,
                    normalized=value,
                    status="observed" if value is not None else "candidate",
                    evidence=[ref],
                )
            )
    return c.ExtractionResult(kind="extraction", fields=fields)


def validate(data):
    for check in data["checks"]:
        if check["code"] in {"STOCK_SHORT", "ITEM_MISSING", "ZERO_STOCK"}:
            item = check["item"]
            tool = (
                "search_similar_items"
                if check["code"] == "ITEM_MISSING"
                else "lookup_inventory"
            )
            if not any(
                r["name"] == tool and r["result"]["item"] == item
                for r in data["reads"].values()
            ):
                return request(tool, item=item)
            break
    return c.ValidationResult(kind="validation", findings=[])


def decide(packet):
    data = packet.untrusted
    anchor, source = next(iter(data["fields"]["total"].items()))
    ref = next(
        (
            k
            for k, r in data["reads"].items()
            if r["role"] == "Reviewer"
            and r["name"] == "get_invoice_source"
            and r["result"]["locator_id"] == anchor
        ),
        None,
    )
    policy = DemoPolicy()
    if packet.policy.model_dump() != asdict(policy):
        raise ValueError
    if packet.role == "Approval":
        return c.ApprovalProposal(
            kind="approval",
            action="recommend_approval",
            level=minimum_tier(policy, data["candidate"]),
            rules=[packet.policy.revision],
            evidence=[ref or anchor],
            unresolved=[],
            justification="Validated invoice and USD tier",
        )
    if not ref:
        return request("get_invoice_source", locator_id=anchor)
    amount = data["reads"][ref]["result"]["amount_minor"]
    proposal = data["proposal"]
    issue = None
    if amount != source or proposal["unresolved"] or data["verification"]["open"]:
        disposition, reason, step = "unable_to_verify", "OPEN_QUESTION", "AP"
    elif proposal["amount_minor"] != amount:
        issue = "amount_minor"
        disposition, reason, step = "challenge", "AMOUNT_MISMATCH", "reread_amount"
    elif proposal["action"] == "hold":
        disposition, reason, step = "unable_to_verify", "VERIFY_HOLD", "AP"
    elif proposal["action"] != "recommend_approval":
        disposition, reason, step = "unable_to_verify", "NO_REJECTION_BASIS", "AP"
    elif proposal["level"] > minimum_tier(policy, amount):
        disposition, reason, step = "unable_to_verify", "UNSUPPORTED_ESCALATION", "AP"
    elif proposal["level"] != minimum_tier(policy, amount):
        issue = "level"
        disposition, reason, step = "challenge", "TIER_MISMATCH", "recompute"
    else:
        disposition, reason, step = "confirm", "AMOUNT_AND_ROUTE_VERIFIED", "policy"
    return c.ReviewResult(
        kind="review",
        proposal_id=proposal["id"],
        rule=packet.policy.revision,
        evidence=[ref],
        disposition=disposition,
        reason_code=reason,
        contested=issue,
        next_step=step,
        explanation=f"{reason} under {packet.policy.revision} for {amount} USD cents",
    )


class Offline:
    def turn(self, packet: c.Turn):
        if packet.role == "Extraction":
            return extract(packet.untrusted)
        if packet.role == "Validation":
            return validate(packet.untrusted)
        return decide(packet)
