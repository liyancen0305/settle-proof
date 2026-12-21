"""Transport tests only. No Live quality or price measurements."""

import json
from datetime import date
from hashlib import sha256
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from test_s03_intake import CLOCK
from test_s04_validation import bill, snapshot, submit
from test_s05_agents import agent, no_release, scalar, step

from acme.adapters.grok import Config, normalize_usage, parse, payload
from acme.agents import contracts as c
from acme.application.agent_evidence import Registry
from acme.application.bootstrap import Mode, Profile, Settings
from acme.application.service import compose
from acme.application.usage import Rates, Usage, settle

FAKE = "synthetic-test-only"
ENV = dict(
    XAI_API_KEY=FAKE,
    GROK_MODEL="fixture-model",
    ACME_ENABLE_LIVE="1",
    ACME_LIVE_SHA256=sha256(bill()).hexdigest(),
)
RATES = Rates(effective=date(2025, 1, 1), input_per_million="2", output_per_million="8")


@pytest.fixture(autouse=True)
def guard(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unmocked Live transport")

    monkeypatch.setattr(httpx, "HTTPTransport", forbidden)


def live(root, handler, profile=Profile.DEMO, **options):
    config = Config(**(dict(env=ENV, sleep=lambda _: None, jitter=lambda: 0) | options))
    return compose(
        Settings(profile, Mode.LIVE, root),
        CLOCK,
        live_config=config,
        transport=httpx.MockTransport(handler),
    )


def final(**data):
    return dict(
        type="message",
        role="assistant",
        content=[dict(type="output_text", text=json.dumps(data))],
    )


def response(*items, **usage):
    return httpx.Response(
        200, json=dict(status="completed", id="response_1", output=items, usage=usage)
    )


def function(anchor, **changes):
    return (
        dict(
            type="function_call",
            name="get_invoice_source",
            call_id="provider_read",
            arguments=json.dumps(dict(locator_id=anchor, reason_code="verify_total")),
        )
        | changes
    )


@pytest.fixture
def request_packet(monkeypatch):
    monkeypatch.setattr("acme.adapters.grok.continuation", lambda db, p: [])
    return SimpleNamespace(
        role="Extraction",
        untrusted=dict(fields={"total": {}, "lines.1.price": {}}, sources={}, reads={}),
        policy=None,
        repair=False,
        tools={"get_invoice_source": {"type": "object", "properties": {}}},
    )


def test_payload_disables_parallel_tool_calls(request_packet):
    body = json.loads(payload(None, request_packet, "fixture-model"))
    assert body["parallel_tool_calls"] is False


def test_extraction_path_schema(request_packet):
    original = c.ExtractionResult.model_json_schema()
    body = json.loads(payload(None, request_packet, "fixture-model"))
    schema = body["text"]["format"]["schema"]
    path = schema["$defs"]["FieldClaim"]["properties"]["path"]
    assert path["enum"] == sorted(
        request_packet.untrusted["fields"].keys() | Registry.MISSING_PATHS
    )
    assert c.ExtractionResult.model_json_schema() == original


def test_validation_schema_unchanged(request_packet):
    request_packet.role = "Validation"
    body = json.loads(payload(None, request_packet, "fixture-model"))
    assert body["text"]["format"]["schema"] == c.ValidationResult.model_json_schema()


def test_extraction_repair_instructions(request_packet):
    initial = json.loads(payload(None, request_packet, "fixture-model"))["instructions"]
    request_packet.repair = True
    repair = json.loads(payload(None, request_packet, "fixture-model"))["instructions"]
    for rule in (
        "Field paths must be distinct",
        "Observed and candidate claims must use packet field paths",
        "include observed_ref in their evidence list",
        "packet or the registry-approved missing paths",
        "missing claim must use an approved path absent from the packet",
        "normalized and observed_ref set to null and evidence set to []",
        "Money and quantity paths require integer normalized values",
    ):
        assert rule in repair and rule not in initial


def test_registry_absent_claim_paths():
    registry = Registry.__new__(Registry)
    registry.fields = {"total": {"anchor": 100}}
    registry.sources = {"anchor": object()}
    missing = dict(status="missing", normalized=None, observed_ref=None, evidence=[])
    assert registry.extraction(None, [c.FieldClaim(path="due", **missing)]) is None
    for path in ("total", "unknown"):
        with pytest.raises(ValueError):
            registry.extraction(None, [c.FieldClaim(path=path, **missing)])
    for status in ("observed", "candidate"):
        claim = c.FieldClaim(
            path="due",
            status=status,
            normalized="synthetic",
            observed_ref="anchor",
            evidence=["anchor"],
        )
        with pytest.raises(ValueError):
            registry.extraction(None, [claim])


def test_parse_prefers_valid_result_over_source_read():
    p = SimpleNamespace(role="Extraction", tools=["get_invoice_source"])
    message = extraction("synthetic_total")
    for options in ({}, {"status": "completed"}):
        data = response(function("synthetic_total", **options), message).json()
        result, ref = parse(p, data, FAKE)
        assert isinstance(result, c.ExtractionResult)
        assert result.fields[0].observed_ref == "synthetic_total"
        assert ref is None


def test_parse_rejects_valid_result_with_other_tool():
    p = SimpleNamespace(role="Extraction", tools=["check_duplicate"])
    call = function(
        "synthetic_total",
        name="check_duplicate",
        arguments=json.dumps(dict(reason_code="verify_duplicate")),
    )
    with pytest.raises(ValueError, match="Ambiguous result and function call"):
        parse(p, response(call, extraction("synthetic_total")).json(), FAKE)


def test_parse_rejects_key_in_result_with_source_read():
    p = SimpleNamespace(role="Extraction", tools=["get_invoice_source"])
    message = extraction(FAKE)
    part = message["content"][0]
    # Escape the first character so only the decoded result exposes the key.
    part["text"] = part["text"].replace(FAKE, r"\u0073" + FAKE[1:])
    data = response(function("synthetic_total"), message).json()
    assert FAKE not in json.dumps(data["output"])
    assert FAKE in c.parse(p.role, part["text"]).model_dump_json()
    with pytest.raises(ValueError):
        parse(p, data, FAKE)


def test_parse_ignores_commentary_with_function_call():
    p = SimpleNamespace(role="Extraction", tools=["get_invoice_source"])
    message = dict(type="message", content=[dict(type="output_text", text="Checking.")])
    call = function("synthetic_total")
    for items in ([message, call], [call, message, message]):
        result, ref = parse(p, response(*items).json(), FAKE)
        assert isinstance(result, c.ToolRequest)
        assert result.name == "get_invoice_source" and ref == "provider_read"


def test_parse_rejects_commentary_only():
    p = SimpleNamespace(role="Extraction", tools=["get_invoice_source"])
    message = dict(type="message", content=[dict(type="output_text", text="Checking.")])
    with pytest.raises(ValueError):
        parse(p, response(message).json(), FAKE)


def test_parse_rejects_two_function_calls():
    p = SimpleNamespace(tools={"get_invoice_source": {}})
    data = response(function("source_a"), function("source_b", call_id="read_b")).json()
    with pytest.raises(ValueError):
        parse(p, data, FAKE)


def packet(request):
    body = json.loads(request.content)
    user = json.loads(body["input"][0]["content"])
    data = user["untrusted"]
    anchor = next(iter(data["fields"]["total"]))
    return body, user, anchor


def extraction(anchor):
    return final(
        kind="extraction",
        fields=[
            dict(
                path="total",
                normalized=2900,
                observed_ref=anchor,
                evidence=[anchor],
                status="observed",
            )
        ],
    )


def provider(capture, fail_review=False):
    def handler(request):
        body, user, key = packet(request)
        role = body["text"]["format"]["name"]
        capture.append(
            (request.method, str(request.url), role, [t["name"] for t in body["tools"]])
        )
        assert request.headers["authorization"] == "Bearer " + FAKE
        assert not body["store"] and 0 < body["max_output_tokens"] <= 4096
        assert body["model"] == "fixture-model" and FAKE.encode() not in request.content
        assert b"account_ref" not in request.content and b"history" not in request.content
        for tool in body["tools"]:
            assert (
                tool["type"] == "function" and "reason_code" in tool["parameters"]["required"]
            )
            assert tool["parameters"]["properties"]["reason_code"]["enum"]
        if role == "Extraction":
            return response(extraction(key))
        if role == "Validation":
            return response(final(kind="validation", findings=[]))
        rule = user["policy"]["revision"]
        if role == "Approval":
            return response(
                final(
                    kind="approval",
                    action="recommend_approval",
                    level=1,
                    rules=[rule],
                    evidence=[key],
                    unresolved=[],
                    justification="Verified cents",
                )
            )
        if fail_review:
            return httpx.Response(403, json={"error": FAKE})
        if len(body["input"]) == 1:
            return response(function(key))
        _, call, result = body["input"]
        assert call["call_id"] == result["call_id"] == "provider_read"
        assert result["type"] == "function_call_output"
        read = json.loads(result["output"])
        assert read["untrusted_result"]["amount_minor"] == 2900
        return response(
            final(
                kind="review",
                proposal_id=user["untrusted"]["proposal"]["id"],
                disposition="confirm",
                contested=None,
                evidence=[read["reference"]],
                rule=rule,
                reason_code="verified",
                next_step="policy",
                explanation="Independent read",
            )
        )

    return handler


def test_t14_transport(tmp_path, monkeypatch, caplog):
    calls = []
    a = live(tmp_path / "regular", provider(calls))
    i = submit(a)
    assert step(a, i, actor="auditor").code == "DENIED" and not calls
    for n in range(1, 6):
        r = agent(a, i, n)
    assert r["review_complete"] and r["transport_test"] and not r["payment_allowed"]
    assert calls[0] == (
        "POST",
        "https://api.grok.com/v1/responses",
        "Extraction",
        ["get_invoice_source"],
    )
    assert [c[2] for c in calls] == [
        "Extraction",
        "Validation",
        "Approval",
        "Reviewer",
        "Reviewer",
    ]
    assert agent(a, i, 4)["stage"] == "Tool"
    assert scalar(a, "select count(*) from tool_call") == 1
    assert (
        json.loads(scalar(a, "select request from tool_reservation"))["reason_code"]
        == "verify_total"
    )
    assert submit(a, "repeat").intake_outcome == "LINKED" and len(calls) == 5
    assert FAKE not in caplog.text and FAKE.encode() not in a.app.app_db.read_bytes()
    no_release(a)
    original = type(a.stores).connect

    def isolated(self, name="app", **kw):
        assert self.root != a.app.root
        return original(self, name, **kw)

    monkeypatch.setattr(type(a.stores), "connect", isolated)
    b = live(tmp_path / "eval", provider(calls), Profile.EVALUATION)
    assert b.workspace_id != a.workspace_id
    other = submit(b)
    assert other.invoice_id != i.invoice_id
    assert agent(b, other)["stage"] == "Extraction" and len(calls) == 6
    for n in range(2, 6):
        r = agent(b, other, n)
    assert r["review_complete"] and len(calls) == 10
    no_release(b)


def test_t15_incomplete(tmp_path):
    calls = []
    a = live(tmp_path, provider(calls, True))
    i = submit(a)
    for n in range(1, 5):
        r = agent(a, i, n)
    assert r["review_status"] == "incomplete" and r["reason"] == "MODEL_FAILURE"
    assert r["owner"] == "IT" and len(calls) == 4 and "handoff" not in r
    assert FAKE.encode() not in a.app.app_db.read_bytes()
    no_release(a)


@pytest.mark.parametrize("missing", list(ENV), ids=["key", "model", "opt-in", "permission"])
def test_f25_config(tmp_path, missing):
    calls = []
    a = live(tmp_path, provider(calls), env={k: v for k, v in ENV.items() if k != missing})
    r = agent(a, submit(a))
    assert r["reason"] == "LIVE_CONFIGURATION" and not calls
    assert not scalar(a, "select count(*) from call_usage")
    no_release(a)


@pytest.mark.parametrize(
    "case",
    [
        "mixed_echo",
        "forbidden",
        "missing",
        "unknown",
        "partial",
        "malformed",
        "refused",
        "foreign",
        "smuggled",
        "missing-id",
        "echo",
    ],
    ids=str,
)
def test_t15_invalid(tmp_path, case):
    calls = []

    def handler(req):
        body, _, key = packet(req)
        calls.append(body["instructions"])
        call = function(key)
        if case == "mixed_echo":
            return response(call, extraction(key) | dict(id=FAKE))
        if case == "forbidden":
            return response(function(key, name="approve"))
        if case == "missing":
            return response(function(key, arguments=json.dumps(dict(locator_id=key))))
        if case == "unknown":
            return response(
                function(key, arguments=json.dumps(dict(locator_id=key, reason_code="pay")))
            )
        if case == "smuggled":
            return response(extraction(key) | dict(arguments="{}", call_id="unexpected"))
        if case == "missing-id":
            return response(function(key, call_id=None))
        if case == "echo":
            return response(extraction(key) | dict(id=FAKE))
        if case == "partial":
            return response(call | dict(status="incomplete"))
        if case == "foreign":
            return response(dict(type="function_call_output", call_id="other", output="{}"))
        if case == "refused":
            return response(dict(type="message", content=[dict(type="refusal")]))
        return httpx.Response(200, content=b"{")

    a = live(tmp_path, handler)
    i = submit(a)
    r = agent(a, i)
    if case == "forbidden":
        assert r["reason"] == "TOOL_DENIED" and len(calls) == 1
    else:
        assert r["stage"] == "Repair"
        assert agent(a, i, 2)["reason"] == "INVALID_RESPONSE" and "Repair" in calls[1]
    assert not scalar(a, "select count(*) from tool_reservation")
    assert not scalar(a, "select count(*) from field_observation")
    no_release(a)


def test_t20_retry_settlement(tmp_path):
    waits = []
    reserved = []

    def reserve(db, ctx, call, size, limit):
        assert db.in_transaction and 0 < size <= 65536 and limit == 4096
        reserved.append(call)

    def handler(req):
        with a.stores.write() as db:
            assert (
                db.execute("select call_id from call_usage order by rowid desc").fetchone()[0]
                == reserved[-1]
            )
        if len(reserved) == 1:
            raise httpx.ReadTimeout("redacted")
        if len(reserved) == 2:
            return httpx.Response(
                429, json={"usage": {"fee_usd": "0.001"}}, headers={"x-request-id": "retry_2"}
            )
        return response(
            extraction(packet(req)[2]),
            input_tokens=1000,
            output_tokens=200,
            cached_tokens=100,
            reasoning_tokens=50,
        )

    a = live(tmp_path, handler, sleep=waits.append, rates=RATES, reserve=reserve)
    i = submit(a)
    result = step(a, i)
    assert result.snapshot["agent"]["transport_retries"] == 2 and waits == [1, 4]
    before = result.snapshot["usage"]
    rows = before["attempts"]
    assert [r["call_id"] for r in rows] == reserved and len(set(reserved)) == 3
    assert len({r["turn_id"] for r in rows}) == 1
    assert [r["status"] for r in rows] == ["Timeout", "Transient", "Success"]
    assert [r["fee_source"] for r in rows] == ["Unknown", "Reported", "Estimated"]
    assert [r["http_status"] for r in rows] == [None, 429, 200]
    assert not settle(a, reserved[1], "repeat", Usage(fee_usd="0.001"))
    assert rows[1]["provider_ref"] == "retry_2" and rows[2]["fee_usd"] == "0.0036"
    assert (
        before["known_usd"] == "0.0046"
        and not before["complete"]
        and before["total_usd"] is None
    )
    late = Usage(fee_usd="0.002")
    assert settle(a, reserved[0], "later", late)
    assert not settle(a, reserved[0], "later", late)
    assert snapshot(a, i)["usage"]["total_usd"] == "0.0066"
    assert snapshot(a, i, cutoff=result.event_id)["usage"] == before
    assert scalar(a, "select count(*) from call_settlement") == 1
    assert step(a, i).snapshot == result.snapshot
    no_release(a)


def test_f07_restart_exhaustion(tmp_path):
    import subprocess
    import sys

    a = live(tmp_path, provider([]))
    i = submit(a)
    code = """
import os,sys,httpx
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,'tests/stages')
from test_s07_grok import live,step
def die(delay):
    assert delay==1
    os._exit(74)
a=live(Path(sys.argv[1]),lambda req:httpx.Response(503),sleep=die)
step(a,SimpleNamespace(invoice_id=sys.argv[2]))
"""
    assert (
        subprocess.run(
            [sys.executable, "-c", code, str(tmp_path), i.invoice_id], timeout=15
        ).returncode
        == 74
    )
    assert scalar(a, "select count(*) from call_outcome") == 1
    waits = []
    a = live(tmp_path, lambda req: httpx.Response(500), sleep=waits.append)
    result = step(a, i)
    assert result.snapshot["agent"]["reason"] == "MODEL_FAILURE"
    assert waits == [1, 4] and len(result.snapshot["usage"]["attempts"]) == 3
    assert step(a, i, 2).code == "STALE"
    assert scalar(a, "select count(*) from call_usage") == 3
    no_release(a)


def test_f26_stale(tmp_path):
    def handler(req):
        with a.stores.write() as db:
            db.execute("update run set generation=generation+1")
        return response(extraction(packet(req)[2]), input_tokens=10, output_tokens=20)

    a = live(tmp_path, handler)
    i = submit(a)
    assert step(a, i).code == "STALE"
    assert scalar(a, "select checkpoint from run") == 0
    assert not scalar(a, "select count(*) from field_observation")
    row = snapshot(a, i)["usage"]["attempts"][0]
    assert row["input_tokens"] == 10 and row["fee_source"] == "Unknown"
    assert settle(a, row["call_id"], "late", Usage(fee_usd="0.002"))
    assert scalar(a, "select count(*) from stale_turn") == 1
    assert snapshot(a, i)["usage"]["total_usd"] == "0.002"
    no_release(a)


def test_f25_reused_call(tmp_path):
    a = live(tmp_path, lambda req: response(function(packet(req)[2])))
    i = submit(a)
    assert agent(a, i)["stage"] == "Tool"
    assert agent(a, i, 2)["reason"] == "TOOL_DENIED"
    assert scalar(a, "select count(*) from tool_call") == 1
    no_release(a)


def test_f25_repair_after_retry(tmp_path):
    requests = []

    def handler(req):
        requests.append(req.method)
        if len(requests) == 1:
            return httpx.Response(503)
        if len(requests) == 2:
            return response(function(packet(req)[2], arguments="{}"))
        return response(extraction(packet(req)[2]))

    a = live(tmp_path, handler)
    i = submit(a)
    assert agent(a, i)["stage"] == "Repair"
    result = step(a, i, 2).snapshot
    assert result["agent"]["stage"] == "Extraction"
    assert [r["cause"] for r in result["usage"]["attempts"]] == ["initial", "retry", "repair"]
    assert not scalar(a, "select count(*) from tool_reservation")
    no_release(a)


@pytest.fixture
def recorded_envelope():
    """Sanitized Responses shape with synthetic invoice evidence and identifiers."""
    message = extraction("synthetic_total")
    message["id"] = "msg_fixture"
    message["content"][0]["annotations"] = []
    message["content"].insert(0, {"type": "metadata"})
    return dict(
        object="response",
        created_at=1700000000,
        completed_at=1700000001,
        max_output_tokens=4096,
        status="completed",
        error=None,
        incomplete_details=None,
        output=[dict(type="reasoning", summary=[]), message],
        usage=dict(
            input_tokens=1375,
            input_tokens_details=dict(cached_tokens=128),
            output_tokens=2923,
            output_tokens_details=dict(reasoning_tokens=2890),
            total_tokens=4298,
            num_sources_used=0,
            num_server_side_tools_used=0,
            cost_in_usd_ticks=88918500,
            context_details=dict(input_tokens=1375, output_tokens=2926),
        ),
    )


def test_recorded_extraction(tmp_path, recorded_envelope):
    def handler(request):
        text = extraction(packet(request)[2])["content"][0]["text"]
        recorded_envelope["output"][1]["content"][1]["text"] = text
        return httpx.Response(200, json=recorded_envelope)

    a = live(tmp_path, handler)
    result = step(a, submit(a)).snapshot
    (attempt,) = result["usage"]["attempts"]
    assert result["agent"]["stage"] == "Extraction"
    assert attempt["status"] == "Success" and attempt["http_status"] == 200
    assert attempt["input_tokens"] == 1375 and attempt["output_tokens"] == 2923
    assert attempt["cached_tokens"] == 128 and attempt["reasoning_tokens"] == 2890
    assert attempt["fee_source"] == "Reported" and attempt["fee_usd"] == "0.00889185"


def test_recorded_usage_precedence(recorded_envelope):
    raw = recorded_envelope["usage"]
    with pytest.raises(ValidationError):
        Usage.model_validate(raw)
    raw.update(cached_tokens=0, reasoning_tokens=0, fee_usd="0")
    assert normalize_usage(raw) == dict(
        input_tokens=1375, output_tokens=2923, cached_tokens=0, reasoning_tokens=0, fee_usd="0"
    )
    assert normalize_usage(dict(cost_in_usd_ticks=1)) == {"fee_usd": "0.0000000001"}
    assert normalize_usage(dict(cost_in_usd_ticks=True)) == {}


def test_recorded_tool(recorded_envelope):
    p = SimpleNamespace(role="Extraction", tools=["get_invoice_source"])
    call = function("synthetic_total", provider_metadata={})
    recorded_envelope["output"][1] = call
    result, ref = parse(p, recorded_envelope, FAKE)
    assert result.name == "get_invoice_source" and ref == "provider_read"
    call["name"] = "approve"
    with pytest.raises(c.Denied):
        parse(p, recorded_envelope, FAKE)


@pytest.mark.parametrize(
    "case", ["echo", "reasoning_echo", "duplicate_text", "mixed_invalid", "no_action"]
)
def test_recorded_invalid(recorded_envelope, case):
    p = SimpleNamespace(role="Extraction", tools=["get_invoice_source"])
    output = recorded_envelope["output"]
    if case == "echo":
        output[1]["content"][1]["annotations"].append(FAKE)
    elif case == "reasoning_echo":
        output[0]["summary"].append(FAKE)
    elif case == "duplicate_text":
        output[1]["content"].append(output[1]["content"][1])
    elif case == "mixed_invalid":
        output.append(function("synthetic_total", status="incomplete"))
    else:
        output.pop()
    with pytest.raises(ValueError):
        parse(p, recorded_envelope, FAKE)
