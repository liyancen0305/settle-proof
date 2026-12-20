import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

from acme.application.bootstrap import LOCAL, Mode, Profile, Settings, SystemClock
from acme.application.service import compose
from acme.application.synchronous import Failure, drain, intake
from acme.projections.receipt import pick

SCENARIOS = ("correction", "payment-recovery", "vp-rejection", "forged-approval")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid command or configuration. See --help.\n")


def parse_args(argv=None):
    parser = Parser(
        description="Acme Payables • Offline by default. Local invoice intake.",
        allow_abbrev=False,
    )
    selectors = parser.add_mutually_exclusive_group(required=True)
    selectors.add_argument("--invoice_path", type=Path)
    selectors.add_argument("--scenario", choices=SCENARIOS)
    selectors.add_argument("--resume", metavar="INVOICE_ID")
    selectors.add_argument("--serve", action="store_true")
    selectors.add_argument("--evaluate", action="store_true")
    selectors.add_argument("--backup", type=Path)
    selectors.add_argument("--restore", type=Path)
    selectors.add_argument("--reconcile-restore", action="store_true")
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--port", type=int)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--mode", choices=list(Mode), type=Mode, default=Mode.OFFLINE)
    parser.add_argument(
        "--shadow",
        action="store_true",
        help="Offline isolated assessment or blind original viewer",
    )
    parser.add_argument("--isolated-eval", action="store_true")
    args = list(sys.argv[1:] if argv is None else argv)
    keys = [a.partition("=")[0] for a in args if a.startswith("--")]
    if len(keys) != len(set(keys)) or any(a.endswith("=") or not a.strip() for a in args):
        parser.error("invalid option")
    parsed = parser.parse_args(args)
    if (
        bool(parsed.restore) != bool(parsed.destination)
        or (parsed.backup or parsed.restore or parsed.reconcile_restore)
        and (not parsed.workspace or parsed.mode != Mode.OFFLINE)
    ):
        parser.error("invalid maintenance selection")
    if (
        parsed.manifest
        and not parsed.evaluate
        or parsed.evaluate
        and (not parsed.workspace or parsed.mode == Mode.REPLAY)
    ):
        parser.error("invalid evaluation")
    if (
        parsed.port is not None
        and (not parsed.serve or not 1 <= parsed.port <= 65535)
        or parsed.serve
        and parsed.mode != Mode.OFFLINE
    ):
        parser.error("invalid server configuration")
    if parsed.shadow and (
        parsed.mode != Mode.OFFLINE
        or parsed.isolated_eval
        or not (parsed.invoice_path or parsed.serve)
    ):
        parser.error("Shadow requires offline intake or viewer")
    if parsed.isolated_eval and not parsed.invoice_path:
        parser.error("evaluation requires intake")
    if parsed.scenario and parsed.mode != Mode.OFFLINE:
        parser.error("scenarios are offline")
    if parsed.invoice_path and not parsed.invoice_path.is_file():
        parser.exit(
            2, "Invoice unavailable. Check --invoice_path and verify sample coverage.\n"
        )
    profile = (
        Profile.PILOT
        if parsed.shadow
        else Profile.SCENARIO
        if parsed.scenario
        else Profile.EVALUATION
        if parsed.isolated_eval or parsed.evaluate
        else Profile.DEMO
    )
    return parsed, Settings(
        profile, parsed.mode, parsed.workspace, business_calendar=parsed.serve
    )


def save(app, r):
    folder = app.app.root / "receipts"
    if folder.is_symlink():
        raise ValueError
    folder.mkdir(mode=0o700, exist_ok=True)
    target = folder / f"{r.receipt_id}-{r.cutoff}.json"
    data = r.model_dump_json(indent=2)
    import os
    from tempfile import NamedTemporaryFile

    with NamedTemporaryFile(mode="w", dir=folder, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        try:
            os.link(temp, target)
        except FileExistsError:
            if target.is_symlink() or target.read_text() != data:
                raise ValueError from None
    finally:
        temp.unlink()
    base = app.app.root if app.app.settings.profile == Profile.DEMO else app.app.root.parent
    return target.relative_to(base).as_posix()


def output(app, r, **extra):
    ref = save(app, r)
    from hashlib import sha256

    digest = sha256((app.app.root / "receipts" / Path(ref).name).read_bytes()).hexdigest()
    return dict(
        **{key: value for key, value in r.overview.items() if key != "supplier"},
        **pick(
            r.review,
            "last_successful_stage missing_action it_link critique review_complete initial final discrepancy payment_allowed transport_test",
        ),
        **pick(r.payment, "payment_id bank_reference attempts target_date"),
        revision=r.overview["row_version"],
        approval_status=r.approval["state"],
        required_roles=r.approval.get("obligations"),
        round_id=r.approval.get("round_id"),
        decisions=[
            pick(d, "step actor_id recorded_at outcome")
            | ({"reason": d["reason"]} if app.app.settings.profile == Profile.SCENARIO else {})
            for d in r.approval.get("decisions", [])
        ],
        findings=[
            pick(c, "code line requested available blocking")
            for c in r.validation.get("checks", [])
            if c["blocking"]
        ],
        payment_status=r.payment["state"],
        run_id=r.run_id,
        receipt_ref=ref,
        receipt_sha256=digest,
        receipt_id=r.receipt_id,
        event_id=r.cutoff,
        workspace_id=r.workspace_id,
        provider_calls=r.processing["provider_calls"],
        provider_cost_usd=r.processing["provider_cost_usd"],
        simulated=True,
        **extra,
    )


def main(argv=None, factory=compose):
    args, settings = parse_args(argv)
    correlation = uuid4().hex

    def emit(event, **data):
        print(
            json.dumps(
                dict(
                    timestamp=SystemClock().now().isoformat(),
                    event=event,
                    mode=settings.mode,
                    correlation_id=correlation,
                )
                | data
            ),
            flush=True,
        )

    def fail(code, status):
        emit(
            "result",
            code=code,
            disposition="ERROR",
            next_action="Check selection, workspace and configuration",
        )
        print(
            "Execution unavailable. Check selection, workspace and configuration.",
            file=sys.stderr,
        )
        return status

    try:
        if args.backup or args.restore or args.reconcile_restore:
            from acme.application.controls import effective
            from acme.application.recovery import Maintenance, safe

            root = safe(args.workspace)
            if not all(
                (root / name).is_file()
                for name in (".stores-ready", ".acme-profile", "app.db", "inventory.db")
            ):
                return fail("MISSING", 2)
            app = factory(settings)
            with app.stores.connect() as db:
                rev = effective(db, "operate")[0]
            command = Maintenance(
                action="backup" if args.backup else "restore" if args.restore else "reconcile",
                snapshot=args.backup or args.restore,
                destination=args.destination,
            )
            result = app.execute(app.fixture("it"), command, rev, correlation)
            if not isinstance(result, dict):
                return fail(result.code, 3)
            emit("maintenance", **result)
            return 0
        if args.evaluate:
            from acme.evaluation.comparison import DEFAULT, evaluate

            try:
                emit(
                    "evaluation",
                    **evaluate(
                        args.workspace, args.manifest or DEFAULT, live=args.mode == Mode.LIVE
                    ),
                )
            except (ValueError, OSError, KeyError, TypeError):
                return fail("INVALID_EVALUATION", 2)
            return 0
        if args.serve:
            import uvicorn

            from acme.entrypoints.web import create_app

            uvicorn.run(
                create_app(factory(settings)),
                host="127.0.0.1",
                port=args.port or 8000,
                proxy_headers=False,
                access_log=False,
            )
            return 0
        if settings.mode == Mode.REPLAY:
            return fail("INVALID_MODE", 2)
        if args.scenario:
            from acme.evaluation.scenarios import demonstrate

            result = demonstrate(args.scenario, settings.workspace, emit, output)
        else:
            if (
                args.resume
                and not ((settings.workspace or LOCAL / "demo") / ".stores-ready").is_file()
            ):
                return fail("MISSING", 2)
            try:
                app = factory(settings)
                turns = []
            except ValueError:
                return fail("INVALID_CONFIGURATION", 2)
            if args.invoice_path:
                with args.invoice_path.open("rb") as source:
                    if args.shadow:
                        from acme.application.intake import Upload
                        from acme.application.synchronous import require

                        assessment = require(
                            app.execute(
                                app.fixture("manager"),
                                Upload(args.invoice_path.name, source),
                                0,
                                correlation,
                            )
                        )
                        emit("result", assessment_id=assessment["id"], pilot="Shadow")
                        return 0
                    item, r = intake(app, args.invoice_path.name, source, turns=turns)
                info = pick(
                    item.model_dump(mode="json"),
                    "item_id attempt_id batch_id prior_item_id classification intake_outcome",
                )
                emit(
                    "intake.validation_completed",
                    **info,
                    invoice_id=item.invoice_id,
                    event_id=item.event_id,
                    timestamp=item.timestamp,
                    workspace_id=app.workspace_id,
                    run_id=r.run_id,
                )
                result = output(app, r) | info
                if item.intake_outcome == "LINKED":
                    result["provider_calls"] = 0
            else:
                r = drain(app, args.resume, turns=turns)
                result = output(app, r)
                result["provider_calls"] = 0
            if turns:
                with app.stores.connect() as db:
                    result["provider_calls"] = db.execute(
                        """select count(*) from audit_event
                        where action='usage.started' and command_id in (select value from json_each(?))""",
                        (json.dumps(turns),),
                    ).fetchone()[0]
        emit("result", **result)
        if result["payment_status"] in ("UNKNOWN", "DISPATCHING") or any(
            c in ("PAID_REVISION", "UNRESOLVED_REVISION") for c in result["reason_codes"]
        ):
            return 4
        if "LIVE_CONFIGURATION" in result["reason_codes"]:
            print("Live configuration or permission unavailable.", file=sys.stderr)
            return 2
        return 3 if result["owner"] == "IT" else 0
    except Failure as exc:
        return fail(str(exc), 2 if str(exc) in ("INVALID", "MISSING", "DENIED") else 3)
    except Exception:
        return fail("UNAVAILABLE", 3)
