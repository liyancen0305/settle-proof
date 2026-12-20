"""Shadow uses a disposable, bankless evaluation workspace for each frozen original."""

import io
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from acme.adapters.storage import opaque
from acme.application.bootstrap import Profile, Settings
from acme.application.intake import FILE_LIMIT, Upload, read_source
from acme.application.service import Request, allowed, compose, error
from acme.application.synchronous import Failure, intake


def assess(s, actor, cmd, rev, key, cid):
    Request(command_id=key, expected_revision=rev)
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
            fingerprint = sha256(cmd.name.encode() + b"\0" + data).hexdigest()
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
        return dict(id=identity)


def blind(s, actor, scope, filters, cid):
    if actor == "editor" and filters == {"kind": "original"} and isinstance(scope, str):
        with s.stores.connect() as db, db:
            db.execute("begin")
            if all(
                allowed(db, actor, k, scope, s._now()) for k in ("read", "evidence", "verify")
            ):
                row = db.execute(
                    "select original from assessment where id=?", (scope,)
                ).fetchone()
                if row:
                    return dict(id=scope, original=json.loads(row[0])["raw_text"])
    if actor == "editor" and scope == "workspace" and filters == {"kind": "originals"}:
        with s.stores.connect() as db, db:
            db.execute("begin")
            if all(
                allowed(db, actor, k, "*", s._now()) for k in ("read", "evidence", "verify")
            ):
                return [
                    dict(id=i, original=json.loads(raw)["raw_text"])
                    for i, raw in db.execute(
                        "select id,original from assessment order by rowid"
                    )
                ]
    return error("DENIED", cid)
