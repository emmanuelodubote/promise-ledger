"""Python mirror of the Promise Ledger Power BI model.

load() applies the same steps as the Power Query queries (types, de-duplicating payments on payment_id,
the prior-month bucket, months on book, the promise status rule). The functions below compute the same
numbers as the DAX measures, so the report can be checked without Power BI and the site replica can show
them. Measure names match the model.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

BUCKETS = ["Current", "1-29", "30-59", "60-89", "90+", "Charged off"]
CUTOFF = pd.Timestamp("2020-12-31")
REPORT_YEAR = 2020


@dataclass
class Model:
    borrowers: pd.DataFrame
    loans: pd.DataFrame
    statements: pd.DataFrame
    payments_raw: pd.DataFrame
    payments: pd.DataFrame
    contacts: pd.DataFrame
    control: pd.DataFrame


def load(folder: Path) -> Model:
    borrowers = pd.read_csv(folder / "borrowers.csv")
    loans = pd.read_csv(folder / "loans.csv", parse_dates=["origination_date"])
    st = pd.read_csv(folder / "statements.csv", parse_dates=["statement_month"])
    st["bucket_rank"] = st["bucket"].map(BUCKETS.index)
    prev = st[["loan_id", "statement_month", "bucket", "bucket_rank"]].copy()
    prev["statement_month"] = prev["statement_month"] + pd.offsets.MonthEnd(1)
    prev = prev.rename(columns={"bucket": "prior_bucket", "bucket_rank": "prior_rank"})
    st = st.merge(prev, on=["loan_id", "statement_month"], how="left")
    st["rolled_forward"] = st["prior_rank"].notna() & (st["bucket_rank"] > st["prior_rank"])
    st["cured"] = st["prior_rank"].between(1, 4) & (st["bucket_rank"] == 0)
    st = st.sort_values(["loan_id", "statement_month"])
    st["ever_30"] = st.groupby("loan_id")["dpd"].cummax() >= 30
    st = st.merge(loans[["loan_id", "vintage"]], on="loan_id", how="left")
    raw = pd.read_csv(folder / "payments.csv", parse_dates=["payment_date"])
    pays = raw.drop_duplicates("payment_id", keep="first")
    con = pd.read_csv(folder / "contacts.csv", parse_dates=["contact_date", "promise_date"])
    con["has_loan"] = con["loan_id"].isin(loans["loan_id"])
    paid = []
    for r in con.itertuples():
        if r.outcome != "Promise to pay" or pd.isna(r.promise_date):
            paid.append(0.0)
            continue
        p = pays[(pays.loan_id == r.loan_id) & (pays.payment_date >= r.contact_date) & (pays.payment_date <= r.promise_date)]
        paid.append(round(float(p.amount.sum()), 2))
    con["paid_by_promise_date"] = paid

    def status(r):
        if r.outcome != "Promise to pay":
            return ""
        if r.promise_date < r.contact_date:
            return "Invalid"
        if r.paid_by_promise_date + 0.005 >= r.promise_amount:
            return "Kept"
        return "Pending" if r.promise_date > CUTOFF else "Broken"

    con["promise_status"] = [status(r) for r in con.itertuples()]
    control = pd.read_csv(folder / "control_totals.csv")
    return Model(borrowers, loans, st, raw, pays, con, control)


# ---------------------------------------------------------------- portfolio measures
def month_slice(m: Model, month: pd.Timestamp) -> pd.DataFrame:
    return m.statements[m.statements.statement_month == month]


def portfolio(m: Model, month: pd.Timestamp = CUTOFF) -> dict:
    s = month_slice(m, month)
    out = float(s.balance.sum())
    return {
        "Outstanding Balance": out,
        "Active Loans": int((s.balance > 0).sum()),
        "Overdue Balance": float(s[s.dpd >= 1].balance.sum()),
        "Overdue %": float(s[s.dpd >= 1].balance.sum()) / out if out else 0.0,
        "30+ DPD %": float(s[s.dpd >= 30].balance.sum()) / out if out else 0.0,
        "90+ DPD %": float(s[s.dpd >= 90].balance.sum()) / out if out else 0.0,
    }


def year_flows(m: Model, year: int = REPORT_YEAR) -> dict:
    p = m.payments[m.payments.payment_date.dt.year == year]
    s = m.statements[m.statements.statement_month.dt.year == year]
    return {"Collections": float(p.amount.sum()), "Charge-offs": float(s.charge_off.sum())}


def monthly(m: Model, year: int = REPORT_YEAR) -> list[dict]:
    rows = []
    for month in pd.date_range(f"{year}-01-31", f"{year}-12-31", freq="ME"):
        p = portfolio(m, month)
        rows.append(dict(month=month.strftime("%b"), **{k: p[k] for k in ("Outstanding Balance", "Overdue %", "30+ DPD %",
                                                                          "90+ DPD %")},
                         Collections=float(m.payments[(m.payments.payment_date.dt.to_period("M")
                                                       == month.to_period("M"))].amount.sum()),
                         **{"Charge-offs": float(month_slice(m, month).charge_off.sum())}))
    return rows


# ---------------------------------------------------------------- roll rates and vintages
def transitions(m: Model, year: int = REPORT_YEAR) -> dict:
    s = m.statements[(m.statements.statement_month.dt.year == year) & m.statements.prior_bucket.notna()]
    counts = s.groupby(["prior_bucket", "bucket"]).size()
    out = {}
    for fb in BUCKETS[:-1]:
        row = counts.get(fb)
        if row is None:
            continue
        tot = int(row.sum())
        out[fb] = {tb: int(row.get(tb, 0)) for tb in BUCKETS} | {"_total": tot}
    return out


def roll_rates(m: Model, year: int = REPORT_YEAR) -> dict:
    s = m.statements[(m.statements.statement_month.dt.year == year) & m.statements.prior_bucket.notna()]
    delinquent = s[s.prior_rank.between(1, 4)]
    return {"Roll Forward Rate": float(s.rolled_forward.mean()),
            "Cure Rate": float(delinquent.cured.mean()) if len(delinquent) else 0.0}


def ever_30(m: Model) -> dict:
    s = m.statements
    g = s.groupby(["vintage", "months_on_book"])
    return {v: {int(mob): float(x) for mob, x in grp.items()}
            for v, grp in (g.ever_30.sum() / g.loan_id.nunique()).groupby(level=0)
            for grp in [grp.droplevel(0)]}


# ---------------------------------------------------------------- promises
def promises(m: Model, by: str | None = None) -> dict | list[dict]:
    c = m.contacts[(m.contacts.outcome == "Promise to pay") & (m.contacts.promise_status != "Invalid") & m.contacts.has_loan]

    def measures(g):
        kept, broken = int((g.promise_status == "Kept").sum()), int((g.promise_status == "Broken").sum())
        return {"Promises Made": len(g), "Promises Kept": kept, "Promises Broken": broken,
                "Promises Pending": int((g.promise_status == "Pending").sum()),
                "Promise Kept Rate": kept / (kept + broken) if kept + broken else 0.0,
                "Promised Amount": float(g.promise_amount.sum()), "Paid on Promises": float(g.paid_by_promise_date.sum())}

    if by is None:
        return measures(c)
    return [dict({by: k}, **measures(g)) for k, g in c.groupby(by)]


# ---------------------------------------------------------------- data checks (tie to the source control totals)
def checks(m: Model) -> list[dict]:
    loaded = {
        "borrowers.csv": (len(m.borrowers), 0.0),
        "loans.csv": (len(m.loans), float(m.loans.principal.sum())),
        "statements.csv": (len(m.statements), float(m.statements.balance.sum())),
        "payments.csv": (len(m.payments), float(m.payments.amount.sum())),
        "contacts.csv": (len(m.contacts), 0.0),
    }
    out = []
    for r in m.control.itertuples():
        rows, amt = loaded[r.file]
        ok = rows == r.rows and abs(amt - r.amount) < 0.01
        out.append(dict(file=r.file, control_rows=int(r.rows), loaded_rows=rows, control_amount=float(r.amount),
                        loaded_amount=round(amt, 2), status="OK" if ok else "ERROR"))
    return out


def data_quality(m: Model) -> dict:
    return {"Duplicate Payments Removed": len(m.payments_raw) - len(m.payments),
            "Duplicate Amount Removed": round(float(m.payments_raw.amount.sum() - m.payments.amount.sum()), 2),
            "Contacts Without Loan": int((~m.contacts.has_loan).sum()),
            "Invalid Promises": int((m.contacts.promise_status == "Invalid").sum())}
