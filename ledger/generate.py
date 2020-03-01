"""Synthetic collections data for a fictional US consumer lender, January 2019 to December 2020.

Writes the CSV extract the Power BI model loads, the source system's control totals, and an answer key
recorded while simulating (so the Python mirror and the report can be scored against it).

Everything is fictional. The seed makes it reproducible. Reporting focuses on calendar 2020; 2019 is
history for the vintage curves. Data cutoff: December 31, 2020.
"""

from __future__ import annotations

import calendar
import csv
import datetime as dt
import json
import random
from dataclasses import dataclass, field
from pathlib import Path

LENDER = "Mesa Verde Consumer Finance"
SEED = 2020
START = dt.date(2019, 1, 1)
CUTOFF = dt.date(2020, 12, 31)
NEW_LOANS_PER_MONTH = 110
LAST_ORIGINATION = dt.date(2020, 9, 30)

SEGMENTS = {"Prime": (0.30, 0.012, 0.089), "Near-prime": (0.45, 0.030, 0.169), "Subprime": (0.25, 0.065, 0.279)}
# Planted: loans originated in early 2020 miss payments more often.
VINTAGE_FACTOR = {"2020Q1": 1.9, "2020Q2": 1.35}
# Planted: how likely each collector's promises are kept, and how each channel scales it.
COLLECTORS = {"A. Bello": 0.80, "J. Ruiz": 0.72, "K. Osei": 0.64, "M. Chen": 0.56, "T. Walker": 0.48, "S. Patel": 0.40}
CHANNELS = {"Phone": (0.50, 1.00), "SMS": (0.38, 0.88), "Email": (0.26, 0.74), "Letter": (0.16, 0.58)}  # (promise p, keep x)
CHANNEL_MIX = {"Phone": 0.45, "SMS": 0.25, "Email": 0.20, "Letter": 0.10}
BUCKETS = ["Current", "1-29", "30-59", "60-89", "90+", "Charged off"]
STATES = ["TX", "NM", "AZ", "OK", "CO", "LA"]


def bucket_of(k: int) -> str:
    return BUCKETS[min(k, 4)] if k < 6 else "Charged off"


def month_end(y: int, m: int) -> dt.date:
    return dt.date(y, m, calendar.monthrange(y, m)[1])


def add_months(d: dt.date, n: int) -> dt.date:
    y, m = divmod(d.month - 1 + n, 12)
    return month_end(d.year + y, m + 1)


def quarter(d: dt.date) -> str:
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


@dataclass
class Loan:
    loan_id: str
    borrower_id: str
    segment: str
    state: str
    origination: dt.date
    principal: float
    apr: float
    term: int
    payment: float
    offset: int  # days past due inside a bucket, fixed per loan
    collector: str | None = None
    history: list = field(default_factory=list)


def _annuity(p: float, apr: float, n: int) -> float:
    r = apr / 12
    return round(p * r / (1 - (1 + r) ** -n), 2)


def build(out: Path) -> dict:
    rng = random.Random(SEED)
    out.mkdir(parents=True, exist_ok=True)
    loans: list[Loan] = []
    d = dt.date(2019, 1, 15)
    n = 0
    while d <= LAST_ORIGINATION:
        for _ in range(NEW_LOANS_PER_MONTH):
            n += 1
            seg = rng.choices(list(SEGMENTS), [v[0] for v in SEGMENTS.values()])[0]
            principal = round(rng.choice([2500, 4000, 6000, 8000, 12000, 15000, 20000]) * rng.uniform(0.9, 1.1), 2)
            term = rng.choice([24, 36, 48])
            apr = SEGMENTS[seg][2]
            day = rng.randint(1, calendar.monthrange(d.year, d.month)[1])
            loans.append(Loan(f"L{n:05d}", f"B{n:05d}", seg, rng.choice(STATES),
                              dt.date(d.year, d.month, day), principal, apr, term, _annuity(principal, apr, term),
                              rng.randint(5, 25)))
        d = (d.replace(day=28) + dt.timedelta(days=10)).replace(day=15)

    payments, statements, contacts = [], [], []
    promise_truth = []
    pay_n = con_n = 0
    collectors = list(COLLECTORS)

    def pay(loan, date, amount, method=None):
        nonlocal pay_n
        if date > CUTOFF or amount <= 0:
            return 0.0
        pay_n += 1
        payments.append(dict(payment_id=f"P{pay_n:06d}", loan_id=loan.loan_id, payment_date=date.isoformat(),
                             amount=round(amount, 2), method=method or rng.choice(["ACH", "ACH", "Card", "Check"])))
        return round(amount, 2)

    for loan in loans:
        k, bal = 0, loan.principal
        month = add_months(loan.origination, 1)
        vint = quarter(loan.origination)
        p_miss = SEGMENTS[loan.segment][1] * VINTAGE_FACTOR.get(vint, 1.0)
        mob = 0
        while month <= CUTOFF and bal > 0.005:
            mob += 1
            y, m = month.year, month.month
            due = round(min(loan.payment * (k + 1), bal * (1 + loan.apr / 12)), 2)
            sched = min(loan.payment, due)
            paid = 0.0
            if k == 0:
                if rng.random() >= p_miss:
                    paid += pay(loan, dt.date(y, m, rng.randint(5, 28)), sched)
            else:
                promised = False
                if loan.collector is None:
                    loan.collector = collectors[int(loan.loan_id[1:]) % len(collectors)]
                if rng.random() < 0.8:
                    con_n += 1
                    channel = rng.choices(list(CHANNEL_MIX), list(CHANNEL_MIX.values()))[0]
                    # promise windows never reach the next month's day 5; December 2020 has no next month
                    cdate = dt.date(y, m, rng.randint(5, 28 if (y, m) == (2020, 12) else 20))
                    p_prom, keep_x = CHANNELS[channel]
                    row = dict(contact_id=f"C{con_n:06d}", loan_id=loan.loan_id, contact_date=cdate.isoformat(),
                               collector=loan.collector, channel=channel, outcome="", promise_amount="",
                               promise_date="")
                    if rng.random() < p_prom:
                        amt = due if rng.random() < 0.6 else sched
                        pdate = cdate + dt.timedelta(days=rng.randint(2, 14))
                        kept = rng.random() < COLLECTORS[loan.collector] * keep_x
                        promised = True
                        row.update(outcome="Promise to pay", promise_amount=f"{amt:.2f}", promise_date=pdate.isoformat())
                        if kept:
                            pd_ = cdate + dt.timedelta(days=rng.randint(0, (pdate - cdate).days))
                            paid += pay(loan, pd_, amt)
                        elif rng.random() < 0.3:
                            paid += pay(loan, cdate + dt.timedelta(days=rng.randint(0, (pdate - cdate).days)), amt * 0.5)
                        # outcome by the data rule: kept when the promised amount is paid by the promised date
                        # (only payments up to the cutoff count); pending when that date is after the cutoff
                        by_date = kept and pd_ <= CUTOFF
                        status = "Kept" if by_date else ("Pending" if pdate > CUTOFF else "Broken")
                        promise_truth.append(dict(contact_id=row["contact_id"], collector=loan.collector,
                                                  channel=channel, status=status, amount=amt))
                    else:
                        row["outcome"] = rng.choice(["No answer", "Left message", "Refused", "Paid in call"])
                        if row["outcome"] == "Paid in call":
                            paid += pay(loan, cdate, due)
                    contacts.append(row)
                if paid < 0.005 and not promised:  # self-cure, only when no promise is open this month
                    r = rng.random()
                    if r < 0.18:
                        paid += pay(loan, dt.date(y, m, rng.randint(5, 28)), due)
                    elif r < 0.40:
                        paid += pay(loan, dt.date(y, m, rng.randint(5, 28)), sched)
            interest = round(bal * loan.apr / 12, 2)
            prior_k = k
            if paid + 0.005 >= due:
                k = 0
            elif paid + 0.005 >= sched and k > 0:
                pass
            else:
                k += 1
            bal = round(bal + interest - paid, 2)
            charge_off = 0.0
            if k >= 6:
                charge_off, bal = bal, 0.0
            dpd = 0 if k == 0 else (min(k, 6) - 1) * 30 + loan.offset
            loan.history.append((month, prior_k, k, mob))
            statements.append(dict(loan_id=loan.loan_id, statement_month=month.isoformat(), months_on_book=mob,
                                   balance=max(bal, 0.0), amount_due=due, amount_paid=round(paid, 2), dpd=dpd,
                                   bucket=bucket_of(k), charge_off=round(charge_off, 2)))
            if k >= 6:
                break
            month = add_months(month, 1)

    # ---------------------------------------------------------- planted data-quality issues
    dq = {}
    dups = rng.sample(payments, 6)
    raw_payments = payments + [dict(p) for p in dups]
    dq["duplicate_payments"] = dict(rows=len(dups), amount=round(sum(p["amount"] for p in dups), 2),
                                    ids=[p["payment_id"] for p in dups])
    orphans = []
    for i in range(3):
        c = dict(rng.choice(contacts))
        con_n += 1
        c.update(contact_id=f"C{con_n:06d}", loan_id=f"L9{i:04d}", outcome="No answer", promise_amount="", promise_date="")
        orphans.append(c)
    dq["orphan_contacts"] = [c["contact_id"] for c in orphans]
    invalid = []
    for c in rng.sample([c for c in contacts if c["outcome"] == "Promise to pay"
                         and c["promise_date"] <= "2020-11-30"], 2):
        cd = dt.date.fromisoformat(c["contact_date"])
        c["promise_date"] = (cd - dt.timedelta(days=3)).isoformat()
        invalid.append(c["contact_id"])
    dq["invalid_promises"] = invalid
    promise_truth = [p for p in promise_truth if p["contact_id"] not in invalid]
    all_contacts = contacts + orphans

    # ---------------------------------------------------------- write the extract
    def write(name, rows, cols):
        with open(out / name, "w", newline="") as f:
            w = csv.DictWriter(f, cols)
            w.writeheader()
            w.writerows(rows)

    borrowers = [dict(borrower_id=l.borrower_id, segment=l.segment, state=l.state) for l in loans]
    loan_rows = [dict(loan_id=l.loan_id, borrower_id=l.borrower_id, origination_date=l.origination.isoformat(),
                      vintage=quarter(l.origination), principal=l.principal, apr=l.apr, term_months=l.term,
                      monthly_payment=l.payment) for l in loans]
    write("borrowers.csv", borrowers, ["borrower_id", "segment", "state"])
    write("loans.csv", loan_rows, list(loan_rows[0]))
    write("statements.csv", statements, list(statements[0]))
    write("payments.csv", raw_payments, list(payments[0]))
    write("contacts.csv", all_contacts, list(contacts[0]))
    control = [
        dict(file="borrowers.csv", rows=len(borrowers), amount=0),
        dict(file="loans.csv", rows=len(loan_rows), amount=round(sum(l["principal"] for l in loan_rows), 2)),
        dict(file="statements.csv", rows=len(statements), amount=round(sum(s["balance"] for s in statements), 2)),
        dict(file="payments.csv", rows=len(payments), amount=round(sum(p["amount"] for p in payments), 2)),
        dict(file="contacts.csv", rows=len(all_contacts), amount=0),
    ]
    write("control_totals.csv", control, ["file", "rows", "amount"])

    # ---------------------------------------------------------- answer key, from the simulation itself
    def rate(rows, key):
        out = {}
        for r in rows:
            g = out.setdefault(r[key], [0, 0])
            if r["status"] == "Kept":
                g[0] += 1
            if r["status"] in ("Kept", "Broken"):
                g[1] += 1
        return {k: round(a / b, 6) for k, (a, b) in out.items()}

    trans = {}
    for l in loans:
        for i, (month, prior_k, k, mob) in enumerate(l.history):
            if i == 0 or month.year != 2020:
                continue
            fb, tb = bucket_of(prior_k), bucket_of(k)
            trans.setdefault(fb, {}).setdefault(tb, 0)
            trans[fb][tb] += 1
    ever30 = {}
    for l in loans:
        v = quarter(l.origination)
        hit = False
        for month, prior_k, k, mob in l.history:
            hit = hit or k >= 2
            e = ever30.setdefault(v, {}).setdefault(mob, [0, 0])
            e[0] += hit
            e[1] += 1
    key = dict(
        lender=LENDER, cutoff=CUTOFF.isoformat(), seed=SEED,
        planted=dict(collectors=COLLECTORS, channels={c: dict(promise=p, keep_factor=x) for c, (p, x) in CHANNELS.items()},
                     vintage_factor=VINTAGE_FACTOR, data_quality=dq),
        promises=dict(made=len(promise_truth), kept=sum(p["status"] == "Kept" for p in promise_truth),
                      broken=sum(p["status"] == "Broken" for p in promise_truth),
                      pending=sum(p["status"] == "Pending" for p in promise_truth),
                      kept_rate_by_collector=rate(promise_truth, "collector"),
                      kept_rate_by_channel=rate(promise_truth, "channel")),
        transitions_2020=trans,
        ever_30_by_vintage={v: {str(m): round(a / b, 6) for m, (a, b) in sorted(d_.items())} for v, d_ in ever30.items()},
    )
    (out / "answer_key.json").write_text(json.dumps(key, indent=1) + "\n")
    return key
