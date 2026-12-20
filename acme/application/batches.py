import fcntl
import json
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import urlsplit

from acme.adapters.uploads import BatchLimit, Upload, reconcile, stage
from acme.application import intake, validation
from acme.application.operations import permitted, replay, save
from acme.application.service import Request, allowed


@dataclass(frozen=True)
class Batch:
    files: tuple[Upload, ...]
    email: str | None = None
    parent: str | None = None
    excess: tuple[str, int] | None = None


def validate_email(email):
    if email:
        url = urlsplit(email)
        if (
            len(email) > 2048
            or url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or "\\" in email
            or any(ord(c) <= 32 for c in email)
            or url.port == 0
        ):
            raise ValueError


def execute(s, actor, cmd, rev, key, cid):
    request = Request(command_id=key, expected_revision=rev)
    root = s.app.root
    validate_email(cmd.email)
    if rev or not cmd.excess and (cmd.parent and len(cmd.files) != 1 or not cmd.files):
        raise ValueError

    def access(db):
        now = s._now()
        return permitted(db, actor, "*", now) and allowed(db, actor, "edit", "*", now)

    with s.stores.connect() as db:
        if not access(db):
            with s.stores.write() as write:
                return s._deny(write, actor, cid)
    try:
        if cmd.excess:
            raise BatchLimit(*cmd.excess)
        with stage(root, cmd.files) as files:
            digest = sha256(
                json.dumps(
                    ["batch", cmd.email, cmd.parent, [(f.name, f.digest) for f in files]]
                ).encode()
            ).hexdigest()
            lock = root / ".intake.lock"
            if lock.is_symlink():
                raise ValueError
            with lock.open("ab") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                with s.stores.connect() as db:
                    if prior := replay(db, actor, key, digest, cid):
                        return prior
                    known = {f.digest for f in files if intake.canonical(db, f.digest)}
                # Inspect outside the dispatch lock. Raw bytes stay on the staged streams.
                prepared = {}
                for f in files:
                    if f.digest in known or f.digest in prepared:
                        continue
                    decision, _ = intake.inspect_file(f)
                    pinned = None
                    if decision.classification == "INVOICE":
                        fields = validation.extract(decision.parsed)
                        pinned = (fields, validation.pin(s, fields))
                    prepared[f.digest] = (decision, pinned)
                with s.stores.write() as db:
                    if not access(db):
                        return s._deny(db, actor, cid)
                    if prior := replay(db, actor, key, digest, cid):
                        return prior
                    batch = files[0].batch_id
                    repair = None
                    if cmd.parent:
                        parent = intake.item(db, cmd.parent)
                        if (
                            not parent
                            or parent["prior_item_id"]
                            or parent["outcome"] not in ("FAILED", "RECEIVED")
                        ):
                            raise ValueError
                        repair = db.execute(
                            "select attempt_id from upload_attempt where item_id=? order by attempt_number desc limit 1",
                            (cmd.parent,),
                        ).fetchone()[0]
                    reconcile(root, db)
                    db.execute(
                        "insert into batch values(?,?,?,?)",
                        (batch, actor, cmd.email, cmd.parent),
                    )
                    links = []
                    for f in files:
                        decision, pinned = prepared.get(f.digest, (None, None))
                        previous = intake.canonical(db, f.digest)
                        f.stream.seek(0)
                        data = f.stream.read() if not previous and decision.parsed else None
                        now = s._now()
                        row = intake.receive(db, root, f, previous, (decision, data), now)
                        result = intake.record(
                            db, s, row, f, request, cid, actor, now, None, pinned, repair
                        )
                        links.append(
                            dict(
                                item_id=result.item_id,
                                ordinal=f.ordinal,
                                item_url="/upload-items/" + result.item_id,
                            )
                        )
                        if (
                            cmd.parent
                            and result.classification == "INVOICE"
                            and parent["outcome"] == "FAILED"
                        ):
                            db.execute(
                                "update task set closed=?,revision=revision+1 where subject=? and closed is null",
                                (now, cmd.parent),
                            )
                    response = dict(batch_id=batch, items=links, url="/batches/" + batch)
                    save(
                        db,
                        s,
                        actor,
                        key,
                        cid,
                        digest,
                        "batch",
                        batch,
                        "intake.batch_received",
                        "Received",
                        response,
                    )
                    return response
    except BatchLimit as exc:
        reason, measured = exc.args
        digest = sha256(json.dumps(["limit", reason, measured]).encode()).hexdigest()
        with s.stores.write() as db:
            if not access(db):
                return s._deny(db, actor, cid)
            if prior := replay(db, actor, key, digest, cid):
                return prior
            response = dict(
                rejected=True,
                reason=reason,
                measured=measured,
                explanation="Split into batches of at most 50 files and 50 MiB.",
            )
            save(
                db,
                s,
                actor,
                key,
                cid,
                digest,
                "batch",
                cid,
                "intake.batch_rejected",
                reason,
                response,
            )
            return response
