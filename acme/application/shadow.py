"""Shadow uses a disposable, bankless evaluation workspace for each frozen original."""

import io
import json
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from acme.adapters.storage import opaque
from acme.application import assessment
from acme.application.bootstrap import Profile, Settings
from acme.application.intake import FILE_LIMIT, Upload, read_source
from acme.application.service import Request, allowed, compose, error
from acme.application.synchronous import Failure, intake


def assess(s, actor, cmd, rev, key, cid):
    Request(command_id=key, expected_revision=rev)
    deferred = isinstance(cmd, assessment.Deferred)
    if deferred:
        cmd = cmd.upload
    elif not isinstance(cmd, Upload):
        return assessment.execute(s, actor, cmd, rev, key, cid)
    if (
        actor != "manager"
        or rev
        or not isinstance(cmd, Upload)
        or s.app.settings.mode != "offline"
    ):
        return error("DENIED", cid)
    with s.stores.lock():
        with s.stores.connect() as db:
            if not allowed(db, actor, "verify", "*", s._now()):
                return error("DENIED", cid)
            data = cmd.stream.read(FILE_LIMIT + 1)
            if len(data) > FILE_LIMIT:
                raise ValueError
            fingerprint = sha256(
                (b"deferred" if deferred else b"") + cmd.name.encode() + b"\0" + data
            ).hexdigest()
            old = db.execute(
                "select id,digest from assessment where request=?", (key,)
            ).fetchone()
            if old:
                return dict(id=old[0]) if old[1] == fingerprint else error("CONFLICT", cid)
        with TemporaryDirectory() as root:
            isolated = compose(Settings(Profile.EVALUATION, workspace=Path(root)), s.app.clock)
            try:
                item, _ = intake(isolated, cmd.name, io.BytesIO(data))
            except Failure:
                raise ValueError from None
            if not item.invoice_id:
                raise ValueError
            with isolated.stores.connect() as scratch:
                snapshot = isolated.query(
                    isolated.fixture("editor"), item.invoice_id, {"version": 1}
                ).snapshot
                inventory = snapshot["validation"]["inventory"]
                facts = dict(inventory=inventory, policy=asdict(isolated.app.settings.policy))
                agent = snapshot.get("agent", {})
                final = agent.get("final") if agent.get("review_complete") else None
                candidate = json.dumps(ai_response(final)) if final else None
                source = read_source(scratch, item.document_id)
                results = [
                    json.loads(r[0])
                    for r in scratch.execute("select result from stage_result order by rowid")
                ]
        with s.stores.connect() as db, db:
            db.execute("begin immediate")
            if not allowed(db, actor, "verify", "*", s._now()):
                return error("DENIED", cid)
            identity = opaque()
            db.execute(
                "insert into assessment values(?,?,?,?,?)",
                (identity, source.model_dump_json(), json.dumps(results), key, fingerprint),
            )
            db.execute(
                "insert into frozen_case values(?,?,?,?,?)",
                (
                    identity,
                    json.dumps(facts),
                    Path(cmd.name).suffix.lower(),
                    candidate,
                    int(deferred),
                ),
            )
            db.execute("insert into assignment values(?,?,?,1)", (identity, identity, "editor"))
            if candidate and not deferred:
                db.execute("insert into ai_lock values(?,?,?)", (identity, s._now(), key))
        return dict(id=identity)


def ai_response(final):
    return {k: final[k] for k in ("amount_minor", "currency", "action", "level", "evidence")}
