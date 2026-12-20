"""Conservative experiment cap shared across disposable databases and restarts."""

import os
import sqlite3
from contextlib import closing
from dataclasses import replace

from acme.adapters.grok import Config
from acme.application.budget import Exhausted
from acme.evaluation.manifest import encode
from acme.evaluation.samples import check_root


class Allowance:
    def __init__(self, path, contract, source, requests, cents, bound):
        check_root(path)
        if not all(type(v) is int and 0 < v < 2**31 for v in (requests, cents, bound)):
            raise ValueError
        self.path = path
        self.source = source
        self.model = contract[1]
        self.tokens = contract[2]
        self.requests = requests
        self.cents = cents
        self.bound = bound
        self.key = encode([contract, source, requests, cents, bound])
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("begin immediate")
            db.execute(
                "create table if not exists experiment(id integer primary key, contract text)"
            )
            db.execute(
                "create table if not exists reservations(call text primary key, cents integer,run text)"
            )
            db.execute("insert or ignore into experiment values(1,?)", (self.key,))
            self.validate(db)

    def validate(self, db):
        if db.execute("select contract from experiment where id=1").fetchone() != (self.key,):
            raise ValueError

    def token_bound(self, model, minimum):
        if model != self.model or self.tokens < minimum:
            raise Exhausted
        return self.tokens

    def permitted(self, digest):
        return self.source == digest

    def __call__(self, local, ctx, call, size, limit):
        if not self.permitted(ctx.digest):
            raise ValueError
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("begin immediate")
            self.validate(db)
            count, spent = db.execute(
                "select count(*),coalesce(sum(cents),0) from reservations"
            ).fetchone()
            if count >= self.requests or spent + self.bound > self.cents:
                raise Exhausted
            db.execute("insert into reservations values(?,?,?)", (call, self.bound, ctx.run_id))


def authorize(root, fingerprint, config, transport):
    cfg = config or Config()
    env = cfg.env if cfg.env is not None else os.environ
    if (
        bool(transport) != (cfg.env is not None)
        or env.get("ACME_EXPERIMENT_SHA256") != fingerprint
    ):
        raise ValueError
    source = env["ACME_LIVE_SHA256"]
    model, _ = cfg.resolve(source)
    tokens = 0 if transport else int(env["ACME_EXPERIMENT_BOUND_TOKENS"])
    if not transport and not 0 < tokens <= 1000000:
        raise ValueError
    ledger = root / ("transport-test.db" if transport else "experiment.db")
    cap = Allowance(
        ledger,
        [fingerprint, model, tokens],
        source,
        *[int(env["ACME_EXPERIMENT_" + k]) for k in ("REQUESTS", "CENTS", "BOUND_CENTS")],
    )
    return replace(cfg, reserve=cap)
