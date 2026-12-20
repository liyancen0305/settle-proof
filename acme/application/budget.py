"""Token accounting inside the caller's BEGIN IMMEDIATE transaction."""

from dataclasses import dataclass


class Exhausted(Exception):
    pass


@dataclass(frozen=True)
class Limits:
    soft: int = 800000
    hard: int = 1000000
    version: str = "tokens-v1"

    def __post_init__(self):
        if (
            type(self.soft) is not int
            or type(self.hard) is not int
            or not 0 < self.soft < self.hard < 2**63
            or not self.version
        ):
            raise ValueError


DEFAULT = Limits()


def configured(db, limits):
    if db.execute("pragma user_version").fetchone()[0] >= 13:
        from acme.application.controls import effective

        revision, values = effective(db, "technical")
        if revision:
            return Limits(values["soft"], values["hard"], version=f"tokens-v{revision + 1}")
    return limits


def balance(db, invoice, limits=DEFAULT):
    limits = configured(db, limits)
    settled, pending = db.execute(
        """
    with recursive family(id) as (
      select canonical_id from invoice where invoice_id=?
      union select b.canonical_id from family join invoice a on a.canonical_id=family.id
      join ruling r on a.invoice_id in (r.retired,r.survivor)
      join invoice b on b.invoice_id in (r.retired,r.survivor))
    select coalesce(sum(tokens),0), coalesce(sum(case when tokens is null then ceiling else 0 end),0)
    from allowance join invoice using(invoice_id) left join consumed using(call_id)
    where canonical_id in family""",
        (invoice,),
    ).fetchone()
    return dict(
        policy=limits.version,
        soft=limits.soft,
        hard=limits.hard,
        settled=settled,
        pending=pending,
        remaining=max(0, limits.hard - settled - pending),
        warning=settled + pending >= limits.soft,
    )


def reserve(db, invoice, call, ceiling, limits=DEFAULT):
    if (
        not db.in_transaction
        or type(ceiling) is not int
        or not 0 < ceiling <= balance(db, invoice, limits)["remaining"]
    ):
        raise Exhausted
    db.execute(
        "insert into allowance values(?,?,?,?)",
        (call, invoice, ceiling, configured(db, limits).version),
    )


def reconcile(db, call, usage, proof):
    if usage.input_tokens is None or usage.output_tokens is None:
        return False
    total = usage.input_tokens + usage.output_tokens
    prior = db.execute("select tokens from consumed where call_id=?", (call,)).fetchone()
    if prior:
        if prior[0] != total:
            raise ValueError
        return False
    db.execute("insert into consumed values(?,?,?)", (call, total, proof))
    return True
