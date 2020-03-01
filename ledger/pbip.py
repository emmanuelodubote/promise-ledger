"""Write the Promise Ledger Power BI Project (.pbip) as text: a TMDL semantic model and a PBIR report.

Layout (Power BI Desktop, PBIP with TMDL and PBIR enabled):
    Promise Ledger.pbip
    Promise Ledger.SemanticModel/definition.pbism
    Promise Ledger.SemanticModel/definition/{database,model,expressions,relationships}.tmdl
    Promise Ledger.SemanticModel/definition/tables/*.tmdl
    Promise Ledger.Report/definition.pbir
    Promise Ledger.Report/definition/{version,report}.json, pages/pages.json, pages/<page>/page.json,
        pages/<page>/visuals/<visual>/visual.json
    Promise Ledger.Report/StaticResources/RegisteredResources/PromiseLedgerTheme.json
    data/*.csv

Every measure carries a description (/// in TMDL) and a display folder. The model loads the CSVs through
Power Query from the folder named in the DataFolder parameter.
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

NAME = "Promise Ledger"
NS = uuid.UUID("6f1d3e2a-1c2b-4f5e-9a8b-7c6d5e4f3a2b")
T = "\t"
SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition"
PALETTE = ["#3a6db0", "#c2622f", "#1f9474", "#c98d1c", "#6b5bb8"]


def tag(*parts) -> str:
    return str(uuid.uuid5(NS, "/".join(parts)))


# ---------------------------------------------------------------- model spec
# column: (name, dataType, summarizeBy, formatString or None, extra properties)
CSV_TABLES = {
    "Borrowers": ("borrowers.csv", [("borrower_id", "string"), ("segment", "string"), ("state", "string")]),
    "Loans": ("loans.csv", [("loan_id", "string"), ("borrower_id", "string"), ("origination_date", "dateTime"),
                            ("vintage", "string"), ("principal", "double"), ("apr", "double"),
                            ("term_months", "int64"), ("monthly_payment", "double")]),
    "Statements": ("statements.csv", [("loan_id", "string"), ("statement_month", "dateTime"),
                                      ("months_on_book", "int64"), ("balance", "double"), ("amount_due", "double"),
                                      ("amount_paid", "double"), ("dpd", "int64"), ("bucket", "string"),
                                      ("charge_off", "double")]),
    "Payments": ("payments.csv", [("payment_id", "string"), ("loan_id", "string"), ("payment_date", "dateTime"),
                                  ("amount", "double"), ("method", "string")]),
    "PaymentsRaw": ("payments.csv", [("payment_id", "string"), ("loan_id", "string"), ("payment_date", "dateTime"),
                                     ("amount", "double"), ("method", "string")]),
    "Contacts": ("contacts.csv", [("contact_id", "string"), ("loan_id", "string"), ("contact_date", "dateTime"),
                                  ("collector", "string"), ("channel", "string"), ("outcome", "string"),
                                  ("promise_amount", "double"), ("promise_date", "dateTime")]),
    "ControlTotals": ("control_totals.csv", [("file", "string"), ("rows", "int64"), ("amount", "double")]),
}
M_TYPE = {"string": "type text", "dateTime": "type date", "double": "type number", "int64": "Int64.Type",
          "boolean": "type logical"}
HIDDEN_TABLES = {"PaymentsRaw"}
EXTRA_M = {
    "Payments": [('Deduped', 'Table.Distinct(Typed, {"payment_id"})')],
    "Statements": [
        ('Ranked', 'Table.AddColumn(Typed, "bucket_rank", each List.PositionOf(Buckets, [bucket]), Int64.Type)'),
        ('Prev', 'Table.TransformColumns(Table.SelectColumns(Ranked, {"loan_id", "statement_month", "bucket", '
                 '"bucket_rank"}), {{"statement_month", each Date.EndOfMonth(Date.AddMonths(_, 1)), type date}})'),
        ('PrevNamed', 'Table.RenameColumns(Prev, {{"bucket", "prior_bucket"}, {"bucket_rank", "prior_rank"}})'),
        ('Merged', 'Table.NestedJoin(Ranked, {"loan_id", "statement_month"}, PrevNamed, {"loan_id", '
                   '"statement_month"}, "Prior", JoinKind.LeftOuter)'),
        ('Expanded', 'Table.ExpandTableColumn(Merged, "Prior", {"prior_bucket", "prior_rank"})'),
        ('NewLoans', 'Table.ReplaceValue(Table.ReplaceValue(Expanded, null, "New loan", Replacer.ReplaceValue, '
                     '{"prior_bucket"}), null, -1, Replacer.ReplaceValue, {"prior_rank"})'),
        ('Flags', 'Table.AddColumn(Table.AddColumn(NewLoans, "rolled_forward", each [prior_rank] >= 0 and '
                  '[bucket_rank] > [prior_rank], type logical), "cured", each [prior_rank] >= 1 and [prior_rank] <= 4 '
                  'and [bucket_rank] = 0, type logical)'),
        ('Final', 'Table.TransformColumnTypes(Flags, {{"prior_bucket", type text}, {"prior_rank", Int64.Type}})'),
    ],
}
M_COLUMNS = {"Statements": [("bucket_rank", "int64"), ("prior_bucket", "string"), ("prior_rank", "int64"),
                            ("rolled_forward", "boolean"), ("cured", "boolean")]}
FORMATS = {"principal": "\\$#,0.00", "monthly_payment": "\\$#,0.00", "balance": "\\$#,0.00",
           "amount_due": "\\$#,0.00", "amount_paid": "\\$#,0.00", "charge_off": "\\$#,0.00", "amount": "\\$#,0.00",
           "promise_amount": "\\$#,0.00", "apr": "0.0%", "statement_month": "mmm yyyy",
           "origination_date": "Short Date", "payment_date": "Short Date", "contact_date": "Short Date",
           "promise_date": "Short Date"}
SORT_BY = {("Statements", "bucket"): "bucket_rank", ("Statements", "prior_bucket"): "prior_rank"}

CALC_COLUMNS = {  # table: [(name, dataType, DAX, description)]
    "Statements": [("ever_30", "boolean",
                    "VAR l = Statements[loan_id] VAR m = Statements[statement_month] RETURN CALCULATE ( MAX ( "
                    "Statements[dpd] ), FILTER ( ALL ( Statements ), Statements[loan_id] = l && "
                    "Statements[statement_month] <= m ) ) >= 30",
                    "True once the loan has been 30 or more days past due at any month end up to this one.")],
    "Contacts": [
        ("has_loan", "boolean", "NOT ISBLANK ( RELATED ( Loans[loan_id] ) )",
         "False for contacts whose loan is not in the loan file; they are left out of every rate."),
        ("paid_by_promise_date", "double",
         "VAR l = Contacts[loan_id] VAR c = Contacts[contact_date] VAR p = Contacts[promise_date] RETURN IF ( "
         "Contacts[outcome] = \"Promise to pay\", CALCULATE ( SUM ( Payments[amount] ), FILTER ( ALL ( Payments ), "
         "Payments[loan_id] = l && Payments[payment_date] >= c && Payments[payment_date] <= p ) ) + 0, 0 )",
         "Payments on the loan from the contact date to the promised date, both included."),
        ("promise_status", "string",
         "IF ( Contacts[outcome] <> \"Promise to pay\", BLANK (), IF ( Contacts[promise_date] < "
         "Contacts[contact_date], \"Invalid\", IF ( Contacts[paid_by_promise_date] + 0.005 >= "
         "Contacts[promise_amount], \"Kept\", IF ( Contacts[promise_date] > DATE ( 2020, 12, 31 ), \"Pending\", "
         "\"Broken\" ) ) ) )",
         "Kept: the promised amount was paid by the promised date. Broken: the promised date passed (on or before "
         "the December 31, 2020 data cutoff) without it. Pending: the promised date is after the cutoff. Invalid: "
         "the promised date is before the contact date."),
    ],
}

MEASURES = {  # host table: [(name, DAX, format, folder, description)]
    "Statements": [
        ("Outstanding Balance", "VAR m = MAX ( Statements[statement_month] ) RETURN CALCULATE ( SUM ( "
         "Statements[balance] ), Statements[statement_month] = m )", "\\$#,0", "Portfolio",
         "Balance owed at the last month end in the current filter context."),
        ("Active Loans", "VAR m = MAX ( Statements[statement_month] ) RETURN CALCULATE ( COUNTROWS ( Statements ), "
         "Statements[statement_month] = m, Statements[balance] > 0 )", "#,0", "Portfolio",
         "Loans with a balance at the last month end in context."),
        ("Overdue Balance", "VAR m = MAX ( Statements[statement_month] ) RETURN CALCULATE ( SUM ( Statements[balance] "
         "), Statements[statement_month] = m, Statements[dpd] >= 1 )", "\\$#,0", "Portfolio",
         "Balance of loans 1 or more days past due at the last month end in context."),
        ("Overdue %", "DIVIDE ( [Overdue Balance], [Outstanding Balance] )", "0.0%", "Portfolio",
         "Overdue Balance divided by Outstanding Balance."),
        ("30+ DPD %", "VAR m = MAX ( Statements[statement_month] ) RETURN DIVIDE ( CALCULATE ( SUM ( "
         "Statements[balance] ), Statements[statement_month] = m, Statements[dpd] >= 30 ), [Outstanding Balance] )",
         "0.0%", "Portfolio", "Share of the balance 30 or more days past due at the last month end in context."),
        ("90+ DPD %", "VAR m = MAX ( Statements[statement_month] ) RETURN DIVIDE ( CALCULATE ( SUM ( "
         "Statements[balance] ), Statements[statement_month] = m, Statements[dpd] >= 90 ), [Outstanding Balance] )",
         "0.0%", "Portfolio", "Share of the balance 90 or more days past due at the last month end in context."),
        ("Charge-offs", "SUM ( Statements[charge_off] )", "\\$#,0", "Portfolio",
         "Balances written off when a loan reaches six missed payments, in the months in context."),
        ("Loan-months", "COUNTROWS ( Statements )", "#,0", "Roll rates", "Loan month-end statements in context."),
        ("Transition %", "DIVIDE ( [Loan-months], CALCULATE ( [Loan-months], REMOVEFILTERS ( Statements[bucket], "
         "Statements[bucket_rank] ) ) )", "0.0%", "Roll rates",
         "Share of loans in a prior-month bucket that ended the month in each bucket."),
        ("Roll Forward Rate", "DIVIDE ( CALCULATE ( [Loan-months], Statements[rolled_forward] = TRUE () ), CALCULATE "
         "( [Loan-months], Statements[prior_rank] >= 0 ) )", "0.0%", "Roll rates",
         "Share of loan-months that moved to a worse bucket than the month before (new loans excluded)."),
        ("Cure Rate", "DIVIDE ( CALCULATE ( [Loan-months], Statements[cured] = TRUE () ), CALCULATE ( [Loan-months], "
         "Statements[prior_rank] >= 1, Statements[prior_rank] <= 4 ) )", "0.0%", "Roll rates",
         "Share of loans delinquent last month (1 to 120+ days) that are current this month."),
        ("Ever 30+ %", "DIVIDE ( CALCULATE ( DISTINCTCOUNT ( Statements[loan_id] ), Statements[ever_30] = TRUE () ), "
         "DISTINCTCOUNT ( Statements[loan_id] ) )", "0.0%", "Vintages",
         "Share of loans observed at a month on book that have ever been 30 or more days past due by then."),
    ],
    "Payments": [
        ("Collections", "SUM ( Payments[amount] )", "\\$#,0", "Portfolio",
         "Payments received in the dates in context, after removing duplicate payment rows."),
    ],
    "Contacts": [
        ("Promises Made", "CALCULATE ( COUNTROWS ( Contacts ), Contacts[promise_status] IN { \"Kept\", \"Broken\", "
         "\"Pending\" }, Contacts[has_loan] = TRUE () )", "#,0", "Promises",
         "Valid promises to pay recorded by collectors, on loans in the loan file."),
        ("Promises Kept", "CALCULATE ( COUNTROWS ( Contacts ), Contacts[promise_status] = \"Kept\", "
         "Contacts[has_loan] = TRUE () )", "#,0", "Promises", "Promises paid in full by the promised date."),
        ("Promises Broken", "CALCULATE ( COUNTROWS ( Contacts ), Contacts[promise_status] = \"Broken\", "
         "Contacts[has_loan] = TRUE () )", "#,0", "Promises",
         "Promises whose date has passed without the promised amount being paid."),
        ("Promises Pending", "CALCULATE ( COUNTROWS ( Contacts ), Contacts[promise_status] = \"Pending\", "
         "Contacts[has_loan] = TRUE () )", "#,0", "Promises", "Promises dated after the December 31, 2020 cutoff."),
        ("Promise Kept Rate", "DIVIDE ( [Promises Kept], [Promises Kept] + [Promises Broken] )", "0.0%", "Promises",
         "Kept divided by kept plus broken. Pending promises are left out until their date passes."),
        ("Promised Amount", "CALCULATE ( SUM ( Contacts[promise_amount] ), Contacts[promise_status] IN { \"Kept\", "
         "\"Broken\", \"Pending\" }, Contacts[has_loan] = TRUE () )", "\\$#,0", "Promises",
         "Amount borrowers promised to pay on valid promises."),
        ("Paid on Promises", "CALCULATE ( SUM ( Contacts[paid_by_promise_date] ), Contacts[promise_status] IN { "
         "\"Kept\", \"Broken\", \"Pending\" }, Contacts[has_loan] = TRUE () )", "\\$#,0", "Promises",
         "Payments received between each promise and its promised date."),
    ],
    "ControlTotals": [
        ("Control Rows", "SUM ( ControlTotals[rows] )", "#,0", "Data checks",
         "Row count the source system reported for the extract file."),
        ("Control Amount", "SUM ( ControlTotals[amount] )", "\\$#,0.00", "Data checks",
         "Dollar total the source system reported for the extract file."),
        ("Loaded Rows", "VAR f = SELECTEDVALUE ( ControlTotals[file] ) RETURN CALCULATE ( SWITCH ( f, "
         "\"borrowers.csv\", COUNTROWS ( Borrowers ), \"loans.csv\", COUNTROWS ( Loans ), \"statements.csv\", "
         "COUNTROWS ( Statements ), \"payments.csv\", COUNTROWS ( Payments ), \"contacts.csv\", COUNTROWS ( Contacts ) "
         "), REMOVEFILTERS () )", "#,0", "Data checks", "Rows loaded into the model for the file, after cleaning."),
        ("Loaded Amount", "VAR f = SELECTEDVALUE ( ControlTotals[file] ) RETURN CALCULATE ( SWITCH ( f, "
         "\"loans.csv\", SUM ( Loans[principal] ), \"statements.csv\", SUM ( Statements[balance] ), \"payments.csv\", "
         "SUM ( Payments[amount] ), 0 ), REMOVEFILTERS () )", "\\$#,0.00", "Data checks",
         "Dollar total loaded into the model for the file, after cleaning."),
        ("Check Status", "IF ( [Loaded Rows] = [Control Rows] && ABS ( [Loaded Amount] - [Control Amount] ) < 0.01, "
         "\"OK\", \"ERROR\" )", None, "Data checks", "OK when the loaded rows and dollars agree to the control totals."),
        ("Duplicate Payments Removed", "CALCULATE ( COUNTROWS ( PaymentsRaw ), REMOVEFILTERS () ) - CALCULATE ( "
         "COUNTROWS ( Payments ), REMOVEFILTERS () )", "#,0", "Data checks",
         "Payment rows repeated in the extract with the same payment_id, removed in Power Query."),
        ("Contacts Without Loan", "CALCULATE ( COUNTROWS ( Contacts ), Contacts[has_loan] = FALSE (), REMOVEFILTERS () "
         ")", "#,0", "Data checks", "Contact notes whose loan is not in the loan file."),
        ("Invalid Promises", "CALCULATE ( COUNTROWS ( Contacts ), Contacts[promise_status] = \"Invalid\", "
         "REMOVEFILTERS () )", "#,0", "Data checks", "Promises dated before the contact that recorded them."),
    ],
}
RELATIONSHIPS = [  # from (many) -> to (one)
    ("Loans.borrower_id", "Borrowers.borrower_id"),
    ("Statements.loan_id", "Loans.loan_id"),
    ("Payments.loan_id", "Loans.loan_id"),
    ("Contacts.loan_id", "Loans.loan_id"),
    ("Statements.statement_month", "Calendar.Date"),
    ("Payments.payment_date", "Calendar.Date"),
    ("Contacts.contact_date", "Calendar.Date"),
]
CALENDAR_COLUMNS = [("Year", "int64", "YEAR ( Calendar[Date] )", "0"),
                    ("Month", "string", "FORMAT ( Calendar[Date], \"mmm\" )", None),
                    ("Month Number", "int64", "MONTH ( Calendar[Date] )", "0"),
                    ("Month End", "dateTime", "EOMONTH ( Calendar[Date], 0 )", "mmm yyyy")]


# ---------------------------------------------------------------- TMDL writers
def q(name: str) -> str:
    return f"'{name}'" if any(ch in name for ch in " +%-") or name[0].isdigit() else name


def _col_lines(table, name, dtype, fmt, *, source=None, expr=None, desc=None, hidden=False):
    out = []
    if desc:
        out.append(f"{T}/// {desc}")
    out.append(f"{T}column {q(name)}" + (f" = {expr}" if expr else ""))
    out.append(f"{T}{T}dataType: {dtype}")
    if fmt:
        out.append(f"{T}{T}formatString: {fmt}")
    if hidden:
        out.append(f"{T}{T}isHidden")
    out.append(f"{T}{T}lineageTag: {tag(table, name)}")
    out.append(f"{T}{T}summarizeBy: {'sum' if dtype in ('double',) and name not in ('apr',) else 'none'}")
    if source:
        out.append(f"{T}{T}sourceColumn: {source}")
    if (table, name) in SORT_BY:
        out.append(f"{T}{T}sortByColumn: {SORT_BY[(table, name)]}")
    out.append("")
    return out


def _measure_lines(table, name, dax, fmt, folder, desc):
    out = [f"{T}/// {desc}", f"{T}measure {q(name)} = {dax}"]
    if fmt:
        out.append(f"{T}{T}formatString: {fmt}")
    out.append(f"{T}{T}displayFolder: {folder}")
    out.append(f"{T}{T}lineageTag: {tag(table, 'measure', name)}")
    out.append("")
    return out


def _m_query(table) -> list[str]:
    file, cols = CSV_TABLES[table]
    types = ", ".join(f'{{"{c}", {M_TYPE[t]}}}' for c, t in cols)
    steps = [("Source", f'Csv.Document(File.Contents(DataFolder & "{file}"), [Delimiter = ",", Encoding = 65001, '
                        f'QuoteStyle = QuoteStyle.Csv])'),
             ("Promoted", "Table.PromoteHeaders(Source, [PromoteAllScalars = true])"),
             ("Typed", f'Table.TransformColumnTypes(Promoted, {{{types}}}, "en-US")')]
    if table == "Statements":
        steps.insert(0, ("Buckets", '{"Current", "1-29", "30-59", "60-89", "90+", "Charged off"}'))
    steps += EXTRA_M.get(table, [])
    lines = ["let"]
    for i, (k, v) in enumerate(steps):
        lines.append(f"    {k} = {v}{',' if i < len(steps) - 1 else ''}")
    lines += ["in", f"    {steps[-1][0]}"]
    return lines


def table_tmdl(table: str) -> str:
    out = [f"table {q(table)}", f"{T}lineageTag: {tag(table)}"]
    if table in HIDDEN_TABLES:
        out.append(f"{T}isHidden")
    out.append("")
    for name, dax, fmt, folder, desc in MEASURES.get(table, []):
        out += _measure_lines(table, name, dax, fmt, folder, desc)
    for c, t in CSV_TABLES[table][1] + M_COLUMNS.get(table, []):
        out += _col_lines(table, c, t, FORMATS.get(c), source=c, hidden=c.endswith("_rank"))
    for name, t, dax, desc in CALC_COLUMNS.get(table, []):
        out += _col_lines(table, name, t, FORMATS.get(name), expr=dax, desc=desc)
    out.append(f"{T}partition {q(table)} = m")
    out.append(f"{T}{T}mode: import")
    out.append(f"{T}{T}source =")
    out += [f"{T}{T}{T}{T}{line}" for line in _m_query(table)]
    out += ["", f"{T}annotation PBI_ResultType = Table", ""]
    return "\n".join(out)


def calendar_tmdl() -> str:
    out = ["table Calendar", f"{T}lineageTag: {tag('Calendar')}", f"{T}dataCategory: Time", ""]
    out += [f"{T}column Date", f"{T}{T}dataType: dateTime", f"{T}{T}isKey", f"{T}{T}formatString: Short Date",
            f"{T}{T}lineageTag: {tag('Calendar', 'Date')}", f"{T}{T}summarizeBy: none", f"{T}{T}sourceColumn: [Date]",
            ""]
    for name, t, dax, fmt in CALENDAR_COLUMNS:
        out += _col_lines("Calendar", name, t, fmt, expr=dax)
    out.insert(out.index(f"{T}column Month = FORMAT ( Calendar[Date], \"mmm\" )") + 2,
               f"{T}{T}sortByColumn: 'Month Number'")
    out += [f"{T}partition Calendar = calculated", f"{T}{T}mode: import",
            f"{T}{T}source = CALENDAR ( DATE ( 2019, 1, 1 ), DATE ( 2020, 12, 31 ) )", "",
            f"{T}annotation PBI_ResultType = Table", ""]
    return "\n".join(out)


def model_files() -> dict[str, str]:
    tables = ["Calendar"] + list(CSV_TABLES)
    files = {
        "database.tmdl": f"database\n{T}compatibilityLevel: 1567\n",
        "model.tmdl": "\n".join(["model Model", f"{T}culture: en-US", f"{T}defaultPowerBIDataSourceVersion: powerBI_V3",
                                 f"{T}sourceQueryCulture: en-US", f"{T}dataAccessOptions", f"{T}{T}legacyRedirects",
                                 f"{T}{T}returnErrorValuesAsNull", ""] + [f"ref table {q(t)}" for t in tables]
                                + ["", "ref expression DataFolder", ""]),
        "expressions.tmdl": "\n".join([
            "/// Folder holding the CSV extract, ending with a backslash. Set it to the data folder that ships with "
            "this project (Transform data, Edit parameters).",
            'expression DataFolder = "C:\\PromiseLedger\\data\\" meta [IsParameterQuery = true, Type = "Text", '
            'IsParameterQueryRequired = true]',
            f"{T}lineageTag: {tag('DataFolder')}", "", f"{T}annotation PBI_ResultType = Text", ""]),
        "relationships.tmdl": "\n".join(
            sum(([f"relationship {tag('rel', a, b)}", f"{T}fromColumn: {a}", f"{T}toColumn: {b}", ""]
                 for a, b in RELATIONSHIPS), [])),
        "tables/Calendar.tmdl": calendar_tmdl(),
    }
    for t in CSV_TABLES:
        files[f"tables/{t}.tmdl"] = table_tmdl(t)
    return files


# ---------------------------------------------------------------- report (PBIR)
def _field(entity, prop, measure):
    kind = "Measure" if measure else "Column"
    return {kind: {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def visual(name, vtype, x, y, w, h, roles: dict, title: str):
    state = {}
    for role, fields in roles.items():
        state[role] = {"projections": [{"field": _field(e, p, m), "queryRef": f"{e}.{p}", "nativeQueryRef": p}
                                       for e, p, m in fields]}
    return {
        "$schema": f"{SCHEMA}/visualContainer/1.2.0/schema.json",
        "name": name,
        "position": {"x": x, "y": y, "z": 0, "height": h, "width": w, "tabOrder": 0},
        "visual": {
            "visualType": vtype,
            "query": {"queryState": state},
            "visualContainerObjects": {"title": [{"properties": {
                "show": {"expr": {"Literal": {"Value": "true"}}},
                "text": {"expr": {"Literal": {"Value": f"'{title}'"}}}}}]},
            "drillFilterOtherVisuals": True,
        },
    }


def year_filter(year=2020):
    return {"filters": [{
        "name": "reportYear", "type": "Categorical",
        "field": {"Column": {"Expression": {"SourceRef": {"Entity": "Calendar"}}, "Property": "Year"}},
        "filter": {"Version": 2, "From": [{"Name": "c", "Entity": "Calendar", "Type": 0}],
                   "Where": [{"Condition": {"In": {"Expressions": [
                       {"Column": {"Expression": {"SourceRef": {"Source": "c"}}, "Property": "Year"}}],
                       "Values": [[{"Literal": {"Value": f"{year}L"}}]]}}}]},
    }]}


S, P, C, CT, M = "Statements", "Payments", "Contacts", "ControlTotals", True
PAGES = [
    ("portfolio", "Portfolio overview", year_filter(), [
        visual("cardBalance", "card", 20, 20, 200, 110, {"Values": [(S, "Outstanding Balance", M)]}, "Outstanding balance, Dec 2020"),
        visual("cardOverdue", "card", 230, 20, 200, 110, {"Values": [(S, "Overdue %", M)]}, "Overdue %"),
        visual("card30", "card", 440, 20, 200, 110, {"Values": [(S, "30+ DPD %", M)]}, "30+ DPD %"),
        visual("cardCollections", "card", 650, 20, 200, 110, {"Values": [(P, "Collections", M)]}, "Collections, 2020"),
        visual("cardChargeOffs", "card", 860, 20, 200, 110, {"Values": [(S, "Charge-offs", M)]}, "Charge-offs, 2020"),
        visual("cardKept", "card", 1070, 20, 190, 110, {"Values": [(C, "Promise Kept Rate", M)]}, "Promise kept rate"),
        visual("lineDelinquency", "lineChart", 20, 150, 620, 300,
               {"Category": [("Calendar", "Month", False)], "Y": [(S, "Overdue %", M), (S, "30+ DPD %", M),
                                                                 (S, "90+ DPD %", M)]},
               "Delinquency by month end, share of balance"),
        visual("colCollections", "clusteredColumnChart", 660, 150, 600, 300,
               {"Category": [("Calendar", "Month", False)], "Y": [(P, "Collections", M)]}, "Collections by month"),
        visual("tblChecks", "tableEx", 20, 470, 1240, 230,
               {"Values": [(CT, "file", False), (CT, "Control Rows", M), (CT, "Loaded Rows", M),
                           (CT, "Control Amount", M), (CT, "Loaded Amount", M), (CT, "Check Status", M)]},
               "Data checks: extract tied to the source system control totals"),
    ]),
    ("rollrates", "Roll rates and vintages", year_filter(), [
        visual("cardRoll", "card", 20, 20, 300, 110, {"Values": [(S, "Roll Forward Rate", M)]}, "Roll forward rate, 2020"),
        visual("cardCure", "card", 340, 20, 300, 110, {"Values": [(S, "Cure Rate", M)]}, "Cure rate, 2020"),
        visual("mtxTransitions", "pivotTable", 20, 150, 620, 540,
               {"Rows": [(S, "prior_bucket", False)], "Columns": [(S, "bucket", False)],
                "Values": [(S, "Transition %", M)]}, "Month-to-month transitions, 2020 (row = last month)"),
        visual("lineVintage", "lineChart", 660, 20, 600, 670,
               {"Category": [(S, "months_on_book", False)], "Series": [("Loans", "vintage", False)],
                "Y": [(S, "Ever 30+ %", M)]}, "Ever 30+ days past due by months on book, by vintage"),
    ]),
    ("promises", "Promises kept or broken", None, [
        visual("cardMade", "card", 20, 20, 240, 110, {"Values": [(C, "Promises Made", M)]}, "Promises made"),
        visual("cardKeptRate", "card", 270, 20, 240, 110, {"Values": [(C, "Promise Kept Rate", M)]}, "Kept rate"),
        visual("cardBroken", "card", 520, 20, 240, 110, {"Values": [(C, "Promises Broken", M)]}, "Broken"),
        visual("cardPending", "card", 770, 20, 240, 110, {"Values": [(C, "Promises Pending", M)]}, "Pending (after cutoff)"),
        visual("cardPaid", "card", 1020, 20, 240, 110, {"Values": [(C, "Paid on Promises", M)]}, "Paid by promised date"),
        visual("barCollector", "clusteredBarChart", 20, 150, 620, 300,
               {"Category": [(C, "collector", False)], "Y": [(C, "Promise Kept Rate", M)]}, "Kept rate by collector"),
        visual("colChannel", "clusteredColumnChart", 660, 150, 600, 300,
               {"Category": [(C, "channel", False)], "Y": [(C, "Promise Kept Rate", M)]}, "Kept rate by channel"),
        visual("tblCollector", "tableEx", 20, 470, 1240, 230,
               {"Values": [(C, "collector", False), (C, "Promises Made", M), (C, "Promises Kept", M),
                           (C, "Promises Broken", M), (C, "Promises Pending", M), (C, "Promise Kept Rate", M),
                           (C, "Paid on Promises", M)]}, "Promises by collector"),
    ]),
]

THEME = {
    "name": "Promise Ledger",
    "dataColors": PALETTE + ["#1a1a1a", "#808080"],
    "background": "#FFFFFF", "foreground": "#1A1A1A", "tableAccent": "#1A1A1A",
    "good": "#3E6B5A", "bad": "#773A20", "neutral": "#C98D1C",
    "textClasses": {
        "label": {"fontFace": "Arial", "fontSize": 10, "color": "#1A1A1A"},
        "callout": {"fontFace": "Arial", "fontSize": 24, "color": "#1A1A1A"},
        "title": {"fontFace": "Arial", "fontSize": 12, "color": "#1A1A1A"},
        "header": {"fontFace": "Arial", "fontSize": 12, "color": "#1A1A1A"},
    },
}


def report_files() -> dict[str, dict]:
    files = {
        "definition/version.json": {"$schema": f"{SCHEMA}/versionMetadata/1.0.0/schema.json", "version": "2.0.0"},
        "definition/report.json": {
            "$schema": f"{SCHEMA}/report/1.2.0/schema.json",
            "themeCollection": {"customTheme": {"name": "PromiseLedgerTheme.json", "reportVersionAtImport": "5.55",
                                                "type": "RegisteredResources"}},
            "resourcePackages": [{"name": "RegisteredResources", "type": "RegisteredResources",
                                  "items": [{"name": "PromiseLedgerTheme.json", "path": "PromiseLedgerTheme.json",
                                             "type": "CustomTheme"}]}],
            "settings": {"useStylableVisualContainerHeader": True, "defaultDrillFilterOtherVisuals": True},
        },
        "definition/pages/pages.json": {"$schema": f"{SCHEMA}/pagesMetadata/1.0.0/schema.json",
                                        "pageOrder": [p[0] for p in PAGES], "activePageName": PAGES[0][0]},
        "StaticResources/RegisteredResources/PromiseLedgerTheme.json": THEME,
    }
    for pid, title, filters, visuals in PAGES:
        page = {"$schema": f"{SCHEMA}/page/1.3.0/schema.json", "name": pid, "displayName": title,
                "displayOption": "FitToPage", "height": 720, "width": 1280}
        if filters:
            page["filterConfig"] = filters
        files[f"definition/pages/{pid}/page.json"] = page
        for v in visuals:
            files[f"definition/pages/{pid}/visuals/{v['name']}/visual.json"] = v
    return files


def write(out: Path, data: Path) -> Path:
    if out.exists():
        shutil.rmtree(out)
    sm, rp = out / f"{NAME}.SemanticModel", out / f"{NAME}.Report"
    (out / f"{NAME}.pbip").parent.mkdir(parents=True, exist_ok=True)
    (out / f"{NAME}.pbip").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/pbip/pbipProperties/1.0.0/schema.json",
        "version": "1.0", "artifacts": [{"report": {"path": f"{NAME}.Report"}}],
        "settings": {"enableAutoRecovery": True}}, indent=2))
    (sm / "definition").mkdir(parents=True)
    (sm / "definition.pbism").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.2", "settings": {}}, indent=2))
    for rel, text in model_files().items():
        p = sm / "definition" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    rp.mkdir(parents=True)
    (rp / "definition.pbir").write_text(json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json",
        "version": "4.0", "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}}}, indent=2))
    for rel, obj in report_files().items():
        p = rp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, indent=2))
    (out / "data").mkdir()
    for f in data.glob("*.csv"):
        shutil.copy(f, out / "data" / f.name)
    (out / "README.txt").write_text(
        "Promise Ledger: Power BI Project (PBIP). Synthetic data; Mesa Verde Consumer Finance is fictional.\n\n"
        "1. Unzip anywhere and open 'Promise Ledger.pbip' in Power BI Desktop (PBIP and TMDL enabled).\n"
        "2. Transform data > Edit parameters: set DataFolder to the full path of the data folder here, ending with \\ .\n"
        "   Power Query cannot resolve paths relative to the project, so this one parameter must be set.\n"
        "3. Refresh. Every check on Portfolio overview should show OK.\n\n"
        "Data cutoff: December 31, 2020. Promises dated after it are Pending.\n")
    return out
