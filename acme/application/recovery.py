"""Local demo maintenance under F42 and the authoritative bank write fence."""

import json
import re
import shutil
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import model_validator

from acme.adapters.bank import Payload
from acme.adapters.schema import prohibit
from acme.adapters.storage import MIGRATIONS, Stale, Stores, opaque
from acme.application import controls, operations, payment
from acme.application.bootstrap import LOCAL, PROJECT
from acme.application.service import Request, freeze, grant
from acme.domain.records import Record


class Maintenance(Record):
    action: Literal["backup", "restore", "reconcile"]
    snapshot: Path | None = None
    destination: Path | None = None

    @model_validator(mode="after")
    def paths(self):
        if bool(self.snapshot) != (self.action != "reconcile") or bool(self.destination) != (
            self.action == "restore"
        ):
            raise ValueError
        return self


def safe(path):
    path = path.absolute()
    if (
        path.resolve() != path
        or any(p.is_symlink() for p in (path, *path.parents))
        or (path.is_relative_to(PROJECT) and not path.is_relative_to(LOCAL))
        or any((p / ".acme-profile").exists() for p in path.parents)
    ):
        raise ValueError("unsafe path")
    return path


def digest(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError
    return [path.stat().st_size, sha256(path.read_bytes()).hexdigest()]


def files(root):
    result = {}
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        if name == "originals" and path.is_dir() and not path.is_symlink():
            continue
        if name == "manifest.json":
            digest(path)
            continue
        if not re.fullmatch(r"(app|inventory)\.db|originals/source-[a-f0-9]{32}", name):
            raise ValueError
        result[name] = digest(path)
    return result


def documents(db, root):
    for key, size, checksum in db.execute("select storage_key,size_bytes,digest from document"):
        if (
            not re.fullmatch("source-[a-f0-9]{32}", key)
            or (root / "originals").is_symlink()
            or digest(root / "originals" / key) != [size, checksum]
        ):
            raise ValueError("missing evidence")
        yield key


def metadata(s, db, cutoff):
    return dict(
        format=1,
        workspace=s.workspace_id,
        ledger=s.ledger.ledger_id,
        schemas={k: len(v) for k, v in MIGRATIONS.items()},
        journal=cutoff,
        audit=db.execute("select coalesce(max(event_id),0) from audit_event").fetchone()[0],
    )


def backup(s, db, bank, path, cutoff):
    path.mkdir(mode=0o700)
    (path / "originals").mkdir(mode=0o700)
    for name in ("app", "inventory"):
        with (
            s.stores.connect(name) as origin,
            closing(sqlite3.connect(path / f"{name}.db")) as dest,
        ):
            origin.backup(dest)
    for key in documents(db, s.stores.root):
        shutil.copyfile(s.stores.root / "originals" / key, path / "originals" / key)
    manifest = metadata(s, db, cutoff) | dict(files=files(path))
    file = path / "manifest.json"
    file.write_text(json.dumps(manifest, sort_keys=True))
    identity = digest(file)[1]
    bank.execute(
        "insert or ignore into backup_registry values(?,?)", (identity, s.stores.location())
    )
    return identity


def restore(s, db, bank, path, target, actor):
    file = path / "manifest.json"
    identity = digest(file)[1]
    if not bank.execute("select 1 from backup_registry where digest=?", (identity,)).fetchone():
        raise ValueError
    raw = file.read_bytes()
    if sha256(raw).hexdigest() != identity:
        raise ValueError
    manifest = json.loads(raw)
    if files(path) != manifest["files"] or path in target.parents or target.exists():
        raise ValueError
    target.mkdir(mode=0o700)
    marker = target / ".restoring"
    marker.touch()
    (target / "originals").mkdir(mode=0o700)
    for name, check in manifest["files"].items():
        shutil.copyfile(path / name, target / name)
        if digest(target / name) != check:
            raise ValueError
    (target / ".authority").write_text(str(s.stores.bank_path()))
    stores = Stores(target)
    for name in ("app", "inventory"):
        with stores.connect(name) as copy:
            if (
                copy.execute("pragma integrity_check").fetchone()[0] != "ok"
                or copy.execute("pragma foreign_key_check").fetchone()
                or copy.execute("pragma user_version").fetchone()[0] != len(MIGRATIONS[name])
                or tuple(copy.execute("select * from workspace").fetchone())
                != (s.workspace_id, name, "offline")
            ):
                raise ValueError
    with stores.connect() as copy, copy:
        copy.execute("begin immediate")
        if metadata(s, copy, manifest["journal"]) != {
            k: v for k, v in manifest.items() if k != "files"
        }:
            raise ValueError
        list(documents(copy, target))
        rev, paused = controls.effective(copy, "operate")
        if (
            not paused
            or copy.execute("select ledger_id from dispatch_control").fetchone()[0]
            != s.ledger.ledger_id
        ):
            raise ValueError
        # Only the isolated copy can be rebound. Reinstate immutability before commit.
        copy.execute("drop trigger protect_dispatch_control_update")
        copy.execute("update dispatch_control set location=?", (stores.location(),))
        copy.execute(prohibit("dispatch_control", "update of ledger_id,location"))
        copy.execute("delete from heartbeat")
        copy.execute("""update work set owner=null,expires=null,epoch=epoch+1,
        state=case when state='LEASED' then 'NEEDS_HUMAN' else state end where state!='DONE'""")
        copy.execute("delete from recovery")
        copy.execute(
            "insert into recovery values(?,?,?,null,'[]')",
            (
                identity,
                bank.execute("select generation+1 from ownership").fetchone()[0],
                manifest["journal"],
            ),
        )
        revision = max(rev, controls.effective(db, "operate")[0]) + 1
        row = dict(
            id=opaque(),
            actor=actor,
            action="pause",
            area="operate",
            status="PAUSED",
            base=rev,
            revision=revision,
            reason="Isolated restore",
            recorded=s._now(),
            effective=s._now(),
        )
        copy.execute(
            "insert into control_log values(?,'operate','pause',?)",
            (row["id"], json.dumps(row)),
        )
    (target / ".stores-ready").write_text(s.workspace_id)
    (target / ".acme-profile").write_text("demo")
    bank.execute(
        "update ownership set location=?,generation=generation+1", (stores.location(),)
    )
    marker.unlink()
    return identity, manifest["journal"], revision


def recover_paid(s, db, p, entry, actor):
    key = p["payment_id"]
    subject = p["invoice_id"], p["version"]
    rev = db.execute(
        "select row_version from invoice where invoice_id=? and current_version=?", subject
    ).fetchone()[0]
    op = payment.Operation(
        s,
        actor,
        payment.Transfer(kind="recover", invoice_id=subject[0], version=subject[1]),
        Request(command_id=opaque(), expected_revision=rev),
        opaque(),
    )
    op.key = key
    before = freeze(db, subject[0])
    if p["state"] in ("PLANNED", "RETRYABLE"):
        db.execute("update payment set state='DISPATCHING' where payment_id=?", (key,))
    attempt = opaque()
    db.execute(
        "insert into payment_attempt values(?,?,?,'DISPATCHING',?)",
        (attempt, key, entry["attempt"], entry["recorded_at"]),
    )
    db.execute(
        "insert into payment_observation values(null,?,'lookup',?,'PAID','PAID',?,?,null)",
        (attempt, s._now(), entry["provider_ref"], entry["settled_at"]),
    )
    db.execute(
        "update payment set state='PAID',bank_reference=? where payment_id=?",
        (entry["provider_ref"], key),
    )
    db.execute("update invoice set workflow='CLOSED' where invoice_id=?", (subject[0],))
    op.record(db, before, rev, "payment.lookup", "PAID", False)


def inspect(s, db, bank, actor, apply=False):
    state = db.execute("select * from recovery").fetchone()
    if not state:
        raise Stale
    cutoff = bank.execute("select sequence from highwater").fetchone()[0]
    problems = []
    payments = {p["payment_id"]: p for p in db.execute("select * from payment")}
    latest = {}
    entries = bank.execute("select * from journal order by sequence").fetchall()
    if (
        len(entries) != cutoff
        or cutoff < max(state["cutoff"], state["checked"] or 0)
        or bank.execute("pragma foreign_key_check").fetchone()
    ):
        problems.append(dict(reason="Journal gap"))
    for number, r in enumerate(entries, 1):
        key = r["payment_id"]
        prior = latest.get(key)
        latest[key] = r
        p = payments.get(key)
        reason = None
        if (
            r["sequence"] != number
            or r["attempt"] != (prior["attempt"] + 1 if prior else 1)
            or prior
            and prior["outcome"] != "RETRYABLE"
        ):
            reason = "Journal gap"
        elif not p:
            reason = "Unlinked obligation"
        elif (
            r["payload"] != Payload(**{k: p[k] for k in Payload.model_fields}).model_dump_json()
        ):
            reason = "Payload mismatch"
        elif r["outcome"] == "PENDING":
            reason = "Pending"
        if reason:
            problems.append(dict(reason=reason, payment=key, reference=r["provider_ref"]))
    if len(latest) != bank.execute("select count(*) from transfer").fetchone()[0]:
        problems.append(dict(reason="Incomplete transfer history"))
    changes = []
    for key, p in payments.items():
        row = latest.get(key)
        obs = payment.observation(db, key)
        if not row and p["state"] in ("PLANNED", "CANCELLED") and not obs:
            continue
        if (
            row
            and row["outcome"] == "PAID"
            and p["state"] in ("PLANNED", "RETRYABLE")
            and apply
        ):
            changes.append((p, row))
        elif (
            not row
            or not obs
            or obs["provider_ref"] != row["provider_ref"]
            or obs["outcome"] != row["outcome"]
            or p["state"] in payment.OUTSTANDING
            or (
                p["bank_reference"] != row["provider_ref"]
                if row["outcome"] == "PAID"
                else p["state"] == "PAID"
            )
        ):
            problems.append(
                dict(
                    reason="Unverified status",
                    payment=key,
                    reference=row["provider_ref"] if row else None,
                )
            )
    if not problems:
        for p, row in changes:
            recover_paid(s, db, p, row, actor)
    if apply or problems:
        db.execute("update recovery set checked=?,issues=?", (cutoff, json.dumps(problems)))
        log(
            db,
            s,
            actor,
            dict(
                cutoff=cutoff, incidents=problems, matched=len(changes) if not problems else 0
            ),
        )
    return state["snapshot"], state["cutoff"], cutoff, problems


def log(db, s, actor, data):
    db.execute(
        "insert into recovery_log values(null,?,?,?)", (actor, s._now(), json.dumps(data))
    )


def verify(s, bank):
    if (
        not s.stores.owns(bank)
        or bank.execute("select ledger_id from ledger").fetchone()[0] != s.ledger.ledger_id
        or bank.execute("select workspace_id from workspace").fetchone()[0] != s.workspace_id
    ):
        raise Stale


def status(db):
    row = db.execute("select * from recovery").fetchone()
    if row:
        return dict(
            snapshot=row["snapshot"],
            cutoff=row["cutoff"],
            checked=row["checked"],
            issues=json.loads(row["issues"]),
            blocked=row["checked"] is None or row["issues"] != "[]",
        )


def execute(s, actor, cmd, rev, key, cid):
    Request(command_id=key, expected_revision=rev)
    fingerprint = sha256(f"{rev}:{cmd.model_dump_json()}".encode()).hexdigest()
    with s.stores.write() as db:
        if (
            s.app.settings.profile != "demo"
            or s.app.settings.mode != "offline"
            or not all(
                grant(db, actor, cap, "*", s._now())
                for cap in ("operate", "recover", "query_bank")
            )
        ):
            return s._deny(db, actor, cid)
        if prior := operations.replay(db, actor, key, fingerprint, cid):
            return prior
        if controls.effective(db, "operate") != (rev, True) or not rev:
            raise Stale
        with s.stores.connect("bank") as bank, bank:
            bank.execute("begin immediate")
            verify(s, bank)
            cutoff = bank.execute("select sequence from highwater").fetchone()[0]
            start = cutoff
            issues = []
            if cmd.action == "reconcile":
                identity, start, cutoff, issues = inspect(s, db, bank, actor, True)
                actions = ["Investigate"] if issues else ["Request independent resume"]
            else:
                if db.execute("select 1 from work where state='LEASED'").fetchone():
                    raise Stale
                path = safe(cmd.snapshot)
                if cmd.action == "backup":
                    identity = backup(s, db, bank, path, cutoff)
                    actions = ["Restore in isolation", "Request independent resume"]
                else:
                    identity, start, rev = restore(
                        s, db, bank, path, safe(cmd.destination), actor
                    )
                    actions = ["Reconcile restore"]
            result = dict(
                action=cmd.action,
                snapshot=identity,
                workspace=s.workspace_id,
                ledger=s.ledger.ledger_id,
                generation=bank.execute("select generation from ownership").fetchone()[0],
                journal_start=start,
                journal_end=cutoff,
                unresolved=len(issues) if cmd.action == "reconcile" else None,
                paused=True,
                pause_revision=rev,
                next_actions=actions,
            )
            operations.save(
                db,
                s,
                actor,
                key,
                cid,
                fingerprint,
                "maintenance",
                identity,
                "maintenance." + cmd.action,
                "PAUSED",
                result,
            )
            return result
