"""Frozen calendar assumptions and append-only local schedule revisions."""

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from acme.adapters.storage import Stale
from acme.application import controls

DAY = timedelta(days=1)


def calendar(settings):
    try:
        ZoneInfo(settings.zone)
    except ZoneInfoNotFoundError:
        raise ValueError("Unknown calendar") from None
    holidays = sorted({date.fromisoformat(h).isoformat() for h in settings.holidays})
    return dict(zone=settings.zone, holidays=holidays, calendar="Mon–Fri v1")


def eligible(day, c):
    return day.weekday() < 5 and day.isoformat() not in c["holidays"]


def roll(day, c, step=DAY):
    while not eligible(day, c):
        day += step
    return day


def target(due, c, buffer):
    day = roll(due, c, -DAY)
    for _ in range(buffer):
        day = roll(day - DAY, c, -DAY)
    return day


def local(s, c):
    return (
        s.app.clock.now().astimezone(ZoneInfo(c["zone"])).date()
        if c["zone"]
        else s.app.clock.today()
    )


def fixed(due):
    return dict(
        calendar="P0 fixed date",
        zone=None,
        holidays=[],
        buffer_days=0,
        due_date=due,
        original=due,
        target=due,
        revision=1,
        missed=False,
        proposal=None,
        changes=[],
    )


def save(db, key, c):
    db.execute(
        "insert into payment_schedule values(?,?,?)", (key, c["revision"], json.dumps(c))
    )


def create(db, s, key, due, r):
    c = fixed(due)
    settings = s.app.settings
    if db.execute("pragma user_version").fetchone()[0] < 14:
        return c
    configs = [x for x in controls.history(db, "business") if x["action"] == "activate"]
    if settings.profile == "demo" and (
        configs or settings.business_calendar or settings.holidays
    ):
        c.update(configs[-1]["calendar"] if configs else calendar(settings))
        rev, policy = controls.effective(db, "business")
        days = policy["buffer_days"]
        planned = target(date.fromisoformat(due), c, days)
        instant = (
            db.execute(
                "select max(recorded_at) from decision where round_id=?", (r["round_id"],)
            ).fetchone()[0]
            or r["opened_at"]
        )
        authorized = datetime.fromisoformat(instant).astimezone(ZoneInfo(c["zone"])).date()
        missed = planned < authorized
        c.update(
            buffer_days=days,
            policy_revision=rev,
            original=planned.isoformat(),
            target=planned.isoformat(),
            missed=missed,
            proposal=roll(authorized, c).isoformat() if missed else None,
        )
    save(db, key, c)
    return c


def load(db, p, due):
    if db.execute("pragma user_version").fetchone()[0] >= 14:
        row = db.execute(
            "select revision,data from payment_schedule where payment_id=? order by revision desc limit 1",
            (p["payment_id"],),
        ).fetchone()
        if row:
            c = json.loads(row[1])
            if (
                row[0] != p["schedule_revision"]
                or row[0] != c["revision"]
                or c["due_date"] != due
            ):
                raise Stale
            return c
    if p["schedule_revision"] != 1:
        raise Stale
    return fixed(due)


def change(db, s, p, due, actor, cmd):
    c = load(db, p, due)
    day = date.fromisoformat(cmd.new_date)
    if (
        day.isoformat() != cmd.new_date
        or day < local(s, c)
        or not eligible(day, c)
        or cmd.new_date == c["target"]
    ):
        raise ValueError
    c["revision"] += 1
    c["changes"].append(
        dict(
            previous=c["target"],
            target=cmd.new_date,
            actor=actor,
            reason=cmd.reason,
            recorded=s._now(),
            revision=c["revision"],
        )
    )
    c.update(target=cmd.new_date, missed=False)
    save(db, p["payment_id"], c)
    db.execute(
        "update payment set schedule_revision=? where payment_id=?",
        (c["revision"], p["payment_id"]),
    )
