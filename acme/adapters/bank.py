"""Independent simulated ledger. Every journal row is a committed bank decision."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from acme.adapters.storage import Stores, opaque
from acme.domain.records import Key, Subject


class Payload(Subject):
    amount_minor: int = Field(gt=0)
    currency: Literal["USD"]
    payee_id: Key
    account_ref: Key


@dataclass(frozen=True)
class Bank:
    stores: Stores
    now: Callable[[], str]
    ledger_id: str
    decide: Callable[[], str] = lambda: "PAID"

    def _latest(self, db, key):
        if db.execute("select ledger_id from ledger").fetchone()[0] != self.ledger_id:
            raise ValueError("ledger changed")
        row = db.execute(
            "select * from journal where payment_id=? order by sequence desc limit 1", (key,)
        ).fetchone()
        if row:
            return dict(row) | dict(
                simulated=True,
                ledger_id=self.ledger_id,
            )

    def lookup(self, key):
        with self.stores.connect("bank") as db:
            db.execute("pragma query_only=on")
            return self._latest(db, key)

    def submit(self, key, fields):
        payload = Payload.model_validate(fields).model_dump_json()
        with self.stores.connect("bank") as db, db:
            db.execute("begin immediate")
            if not self.stores.owns(db):
                raise ValueError("retired workspace")
            old = self._latest(db, key)
            if old:
                if old["payload"] != payload:
                    raise ValueError("payment key conflict")
                if old["outcome"] != "RETRYABLE" or old["attempt"] >= 3:
                    return old
            else:
                db.execute("insert into transfer values(?,?)", (key, payload))
            attempt = old["attempt"] + 1 if old else 1
            db.execute(
                "insert into journal values(null,?,?,?,?,?,?)",
                (key, payload, attempt, self.decide(), opaque(), self.now()),
            )
            return self._latest(db, key)
