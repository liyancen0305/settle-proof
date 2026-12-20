import fcntl
import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from acme.adapters.schema import (
    AGENTS,
    APP,
    APPROVAL,
    BANK,
    BLIND,
    CONTROLS,
    EXPORTS,
    FENCE,
    INTAKE,
    INVENTORY,
    OPERATIONS,
    PAYMENTS,
    RECOVERY,
    REPORTING,
    SCHEDULE,
    SUPPORT,
    USAGE,
    VALIDATION,
    VERIFICATION,
    WORK,
    prohibit,
)

FIXTURES = {
    "editor": ("AP", "read evidence edit verify contact approve_ap"),
    "approver": ("AP", "read evidence approve_ap"),
    "manager": ("AP Manager", "read evidence edit verify contact exception schedule"),
    "vp": ("VP", "read evidence approve_vp"),
    "it_peer": ("IT", "recover inspect_jobs"),
    "it": ("IT", "recover inspect_jobs query_bank"),
    "cfo": ("CFO", "read finance"),
    "auditor": ("Auditor", "read evidence audit"),
}
BASE = (
    """
create table workspace(workspace_id text primary key,store text not null,mode text not null) strict;
"""
    + prohibit("workspace", "update")
    + prohibit("workspace", "delete")
)
MIGRATIONS = {
    "app": (
        BASE,
        APP,
        INTAKE,
        VALIDATION,
        AGENTS,
        USAGE,
        APPROVAL,
        PAYMENTS,
        WORK,
        OPERATIONS,
        VERIFICATION,
        SUPPORT,
        CONTROLS,
        SCHEDULE,
        BLIND,
        REPORTING,
        EXPORTS,
        RECOVERY,
    ),
    "bank": (BASE, BANK, FENCE),
    "inventory": (BASE, INVENTORY),
}


def opaque():
    return uuid4().hex


def seed(db, policy):
    db.execute(
        "insert into policy_revision values(?,?)", (policy.revision, json.dumps(asdict(policy)))
    )
    for actor, (role, capabilities) in FIXTURES.items():
        db.execute("insert into actor values(?,?,'Synthetic')", (actor, role))
        for cap in capabilities.split():
            db.execute(
                "insert into grant_record values(?,1,?,?,'*','0001-01-01T00:00:00+00:00',null)",
                (opaque(), actor, cap),
            )


def script(db, sql):
    # executescript would implicitly commit before DDL.
    statement = ""
    for char in sql:
        statement += char
        if char == ";" and sqlite3.complete_statement(statement):
            db.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("incomplete migration")


@dataclass(frozen=True)
class Stores:
    root: Path

    def bank_path(self):
        binding = self.root / ".authority"
        if binding.is_symlink():
            raise ValueError
        if not binding.exists():
            return self.root / "bank.db"
        path = Path(binding.read_text())
        if (
            not path.is_absolute()
            or path.name != "bank.db"
            or path.resolve() != path
            or not path.is_file()
            or (self.root / "bank.db").exists()
        ):
            raise ValueError
        return path

    def owns(self, bank):
        row = bank.execute("select location,generation from ownership").fetchone()
        if not row or row[0] != self.location():
            return False
        with self.connect() as app:
            if app.execute("pragma user_version").fetchone()[0] < 18:
                return row[1] == 1
            generation = app.execute("select generation from recovery").fetchone()
            return row[1] == (generation[0] if generation else 1)

    @contextmanager
    def lock(self, timeout=3):
        path = self.root / ".eligibility.lock"
        if path.is_symlink():
            raise ValueError("unsafe lock")
        with path.open("ab") as stream:
            deadline = monotonic() + timeout
            while True:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if monotonic() >= deadline:
                        raise TimeoutError from None
                    sleep(0.01)
            yield

    @contextmanager
    def connect(self, name="app", *, create=False):
        if name not in MIGRATIONS:
            raise ValueError("unknown store")
        path = self.bank_path() if name == "bank" else self.root / f"{name}.db"
        if (
            path.is_symlink()
            or path.exists()
            and path.stat().st_nlink != 1
            or any(
                Path(str(path) + suffix).is_symlink() for suffix in ("-wal", "-shm", "-journal")
            )
        ):
            raise ValueError("unsafe database")
        with closing(
            sqlite3.connect(
                path.as_uri() + ("?mode=rwc" if create else "?mode=rw"),
                uri=True,
                timeout=2,
                isolation_level=None,
            )
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("pragma foreign_keys=on")
            db.execute("pragma recursive_triggers=on")
            if db.execute("pragma foreign_keys").fetchone()[0] != 1:
                raise RuntimeError("foreign keys unavailable")
            yield db

    @contextmanager
    def write(self, *, accounting=False):
        with self.lock(), self.connect() as db, db:
            db.execute("begin immediate")
            with business_write(db, accounting):
                yield db

    def location(self):
        from hashlib import sha256

        paths = [self.root / "app.db", self.bank_path()]
        return sha256(
            str([(str(p), p.stat().st_dev, p.stat().st_ino) for p in paths]).encode()
        ).hexdigest()

    def migrate(self, settings):
        identity = None
        with self.lock():
            marker = self.root / ".stores-ready"
            if marker.is_symlink():
                raise ValueError("unsafe workspace marker")
            initialized = marker.exists()
            if (
                (self.root / ".restoring").exists()
                or not initialized
                and (self.root / ".authority").exists()
            ):
                raise ValueError("incomplete restore")
            if initialized and (self.root / ".authority").exists():
                with self.connect() as app:
                    if (
                        app.execute("select location from dispatch_control").fetchone()[0]
                        != self.location()
                    ):
                        raise ValueError("restored workspace requires reconciliation")
            if initialized:
                identity = marker.read_text()
                if not identity or any(
                    not (
                        self.bank_path() if name == "bank" else self.root / f"{name}.db"
                    ).is_file()
                    for name in MIGRATIONS
                ):
                    raise ValueError("incomplete workspace")
            for name, migrations in MIGRATIONS.items():
                with self.connect(name, create=not initialized) as db:
                    if initialized and not db.execute("pragma user_version").fetchone()[0]:
                        raise ValueError("uninitialized store")
                    with db:
                        db.execute("begin immediate")
                        db.execute(
                            "create table if not exists migration(version integer primary key) strict"
                        )
                        history = [
                            r[0]
                            for r in db.execute(
                                "select version from migration order by version"
                            )
                        ]
                        if (
                            history != list(range(1, len(history) + 1))
                            or len(history) > len(migrations)
                            or db.execute("pragma user_version").fetchone()[0] != len(history)
                        ):
                            raise ValueError("unsupported schema")
                        if history:
                            row = db.execute("select * from workspace").fetchone()
                            if (
                                not row
                                or row["mode"] != settings.mode
                                or row["store"] != name
                                or identity
                                and identity != row["workspace_id"]
                            ):
                                raise ValueError("workspace mismatch")
                            identity = row["workspace_id"]
                        # Commit the complete pending sequence per store. A failed
                        # backfill must leave the previous schema usable.
                        for version, sql in enumerate(
                            migrations[len(history) :], len(history) + 1
                        ):
                            script(db, sql)
                            if version == 1:
                                identity = identity or opaque()
                                db.execute(
                                    "insert into workspace values(?,?,?)",
                                    (identity, name, settings.mode),
                                )
                            if name == "bank" and sql == FENCE:
                                db.execute(
                                    "insert into ownership values(1,?,1)", (self.location(),)
                                )
                            if version == 2 and name == "app":
                                seed(db, settings.policy)
                            db.execute("insert into migration values(?)", (version,))
                            db.execute(f"pragma user_version={version}")
                            if name == "app" and version == 9 and sql == WORK:
                                from acme.application.work import flush

                                flush(db)
                            if name == "app" and version == 10 and sql == OPERATIONS:
                                from acme.application.operations import backfill

                                backfill(db)
            if len(MIGRATIONS["app"]) >= 8:
                with self.connect("bank") as bank, self.connect() as db:
                    ledger = bank.execute("select ledger_id from ledger").fetchone()[0]
                    binding = db.execute(
                        "select ledger_id,location from dispatch_control"
                    ).fetchone()
                    if not binding:
                        db.execute(
                            "insert into dispatch_control values(1,?,?,0)",
                            (ledger, self.location()),
                        )
                    elif tuple(binding) != (ledger, self.location()):
                        raise ValueError("restored workspace requires reconciliation")
            if len(MIGRATIONS["app"]) >= 3:
                from acme.adapters.uploads import reconcile

                with self.connect() as db:
                    reconcile(self.root, db)
            if not initialized:
                with marker.open("x") as output:
                    output.write(identity)
        return identity


class Stale(Exception):
    pass


def advance(db, step, result):
    changed = db.execute(
        """update run set checkpoint=checkpoint+1 where invoice_id=:invoice_id and version=:version
    and run_id=:run_id and owner=:owner and generation=:generation and checkpoint=:expected
    and exists(select 1 from invoice where invoice_id=:invoice_id and current_version=:version)""",
        step.model_dump(),
    )
    if changed.rowcount != 1:
        raise Stale
    db.execute(
        "insert into stage_result values(?,?,?,?,?)",
        (
            step.run_id,
            step.expected + 1,
            step.stage,
            step.pass_number,
            json.dumps(result, allow_nan=False),
        ),
    )


def append_record(db, record):
    from acme.domain.records import Evidence, Finding, Observation

    table = {Evidence: "evidence", Observation: "field_observation", Finding: "finding"}[
        type(record)
    ]
    values = type(record).model_validate(record).model_dump()
    if table == "evidence":
        values["locator"] = record.locator.model_dump_json()
    db.execute(
        f"insert into {table} ({','.join(values)}) values ({','.join('?' for _ in values)})",
        tuple(values.values()),
    )


@contextmanager
def business_write(db, accounting=False):
    from acme.application.work import active, flush

    lease = None if accounting else active.get()
    if lease:
        lease.check(db)
    yield
    if lease:
        lease.check(db, committing=True)
    if db.execute("pragma user_version").fetchone()[0] >= 9:
        flush(db)
