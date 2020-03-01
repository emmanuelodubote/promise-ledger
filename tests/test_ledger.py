"""Promise Ledger: the mirror reproduces the answer key, the data checks hold, and the PBIP is well formed."""

import csv
import json
import re
from pathlib import Path

import pytest

from ledger import generate, mirror, pbip

ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("pl")
    key = generate.build(d / "data")
    out = pbip.write(d / "pbip", d / "data")
    return key, mirror.load(d / "data"), out


# ---------------------------------------------------------------- answer key
def test_generator_is_reproducible(built, tmp_path):
    generate.build(tmp_path)
    assert (tmp_path / "statements.csv").read_text() == (built[2] / "data" / "statements.csv").read_text()


def test_promise_rates_match_the_simulation(built):
    key, m, _ = built
    p = mirror.promises(m)
    assert (p["Promises Made"], p["Promises Kept"], p["Promises Broken"], p["Promises Pending"]) == (
        key["promises"]["made"], key["promises"]["kept"], key["promises"]["broken"], key["promises"]["pending"])
    for by, want in (("collector", key["promises"]["kept_rate_by_collector"]),
                     ("channel", key["promises"]["kept_rate_by_channel"])):
        got = {r[by]: r["Promise Kept Rate"] for r in mirror.promises(m, by)}
        assert got == pytest.approx(want, abs=1e-6)


def test_planted_patterns_show_through(built):
    key, m, _ = built
    by_col = {r["collector"]: r["Promise Kept Rate"] for r in mirror.promises(m, "collector")}
    assert max(by_col, key=by_col.get) == "A. Bello" and min(by_col, key=by_col.get) == "S. Patel"
    by_ch = {r["channel"]: r["Promise Kept Rate"] for r in mirror.promises(m, "channel")}
    assert max(by_ch, key=by_ch.get) == "Phone"
    e = mirror.ever_30(m)
    assert e["2020Q1"][9] > max(e[v][9] for v in ("2019Q1", "2019Q2", "2019Q3", "2019Q4"))


def test_roll_rates_and_vintages_match_the_simulation(built):
    key, m, _ = built
    t = mirror.transitions(m)
    for fb, row in key["transitions_2020"].items():
        for tb, n in row.items():
            assert t[fb][tb] == n, (fb, tb)
    e = mirror.ever_30(m)
    for v, d in key["ever_30_by_vintage"].items():
        for mob, x in d.items():
            assert e[v][int(mob)] == pytest.approx(x, abs=1e-6)


def test_promise_rule_never_calls_an_open_promise_broken(built):
    _, m, _ = built
    c = m.contacts
    assert (c[c.promise_status == "Broken"].promise_date <= mirror.CUTOFF).all()
    assert (c[c.promise_status == "Pending"].promise_date > mirror.CUTOFF).all()
    kept = c[c.promise_status == "Kept"]
    assert (kept.paid_by_promise_date + 0.005 >= kept.promise_amount).all()


# ---------------------------------------------------------------- data checks
def test_extract_ties_to_control_totals(built):
    _, m, _ = built
    assert {r["file"]: r["status"] for r in mirror.checks(m)} == dict.fromkeys(
        ["borrowers.csv", "loans.csv", "statements.csv", "payments.csv", "contacts.csv"], "OK")


def test_planted_data_quality_issues_are_caught(built):
    key, m, _ = built
    dq, got = key["planted"]["data_quality"], mirror.data_quality(m)
    assert got["Duplicate Payments Removed"] == dq["duplicate_payments"]["rows"]
    assert got["Duplicate Amount Removed"] == pytest.approx(dq["duplicate_payments"]["amount"])
    assert got["Contacts Without Loan"] == len(dq["orphan_contacts"])
    assert got["Invalid Promises"] == len(dq["invalid_promises"])


def test_checks_fail_when_the_extract_is_short(built, tmp_path):
    _, _, out = built
    d = tmp_path / "data"
    d.mkdir()
    for f in (out / "data").glob("*.csv"):
        lines = f.read_text().splitlines(keepends=True)
        (d / f.name).write_text("".join(lines[:-1] if f.name == "loans.csv" else lines))
    m = mirror.load(d)
    assert {r["file"]: r["status"] for r in mirror.checks(m)}["loans.csv"] == "ERROR"


# ---------------------------------------------------------------- PBIP structure
def test_all_json_parses(built):
    files = list(built[2].rglob("*.json")) + list(built[2].rglob("*.pbi*"))
    assert len(files) > 30
    for f in files:
        json.loads(f.read_text())


def test_project_paths_resolve(built):
    out = built[2]
    pbip_ = json.loads((out / f"{pbip.NAME}.pbip").read_text())
    rep = out / pbip_["artifacts"][0]["report"]["path"]
    assert rep.is_dir()
    ref = json.loads((rep / "definition.pbir").read_text())["datasetReference"]["byPath"]["path"]
    assert (rep / ref / "definition" / "model.tmdl").exists()
    pages = json.loads((rep / "definition/pages/pages.json").read_text())
    assert sorted(pages["pageOrder"]) == sorted(p.name for p in (rep / "definition/pages").iterdir() if p.is_dir())
    report = json.loads((rep / "definition/report.json").read_text())
    for item in report["resourcePackages"][0]["items"]:
        assert (rep / "StaticResources/RegisteredResources" / item["path"]).exists()


def test_tmdl_indentation_is_tabs(built):
    for f in (built[2] / f"{pbip.NAME}.SemanticModel").rglob("*.tmdl"):
        for i, line in enumerate(f.read_text().splitlines(), 1):
            assert not line.startswith(" "), (f.name, i, line)
            depth = len(line) - len(line.lstrip("\t"))
            assert depth <= 4, (f.name, i)


def _model():
    cols = {"Calendar": {"Date"} | {c for c, *_ in pbip.CALENDAR_COLUMNS}}
    for t, (_, cs) in pbip.CSV_TABLES.items():
        cols[t] = {c for c, _ in cs} | {c for c, _ in pbip.M_COLUMNS.get(t, [])} | {
            c for c, *_ in pbip.CALC_COLUMNS.get(t, [])}
    measures = {name: t for t, ms in pbip.MEASURES.items() for name, *_ in ms}
    return cols, measures


def _dax():
    for t, ms in pbip.MEASURES.items():
        for name, dax, *_ in ms:
            yield f"{t}[{name}]", dax
    for t, cs in pbip.CALC_COLUMNS.items():
        for name, _, dax, _ in cs:
            yield f"{t}[{name}]", dax
    for name, _, dax, _ in pbip.CALENDAR_COLUMNS:
        yield f"Calendar[{name}]", dax


def test_every_dax_reference_resolves():
    cols, measures = _model()
    for where, dax in _dax():
        assert dax.count("(") == dax.count(")") and dax.count('"') % 2 == 0, where
        for t, c in re.findall(r"'?([A-Za-z][A-Za-z ]*)'?\[([^\]]+)\]", dax):
            assert t in cols and c in cols[t], (where, t, c)
        for ref in re.findall(r"(?<![\w'\]])\[([^\]]+)\]", dax):
            assert ref in measures, (where, ref)


def test_relationships_sorts_and_visual_fields_resolve(built):
    cols, measures = _model()
    for a, b in pbip.RELATIONSHIPS:
        for x in (a, b):
            t, c = x.split(".")
            assert c in cols[t], x
    for (t, c), s in pbip.SORT_BY.items():
        assert c in cols[t] and s in cols[t]
    for f in (built[2] / f"{pbip.NAME}.Report").rglob("visual.json"):
        v = json.loads(f.read_text())
        for role in v["visual"]["query"]["queryState"].values():
            for p in role["projections"]:
                kind, spec = next(iter(p["field"].items()))
                e, prop = spec["Expression"]["SourceRef"]["Entity"], spec["Property"]
                if kind == "Measure":
                    assert measures.get(prop) == e, (f, prop)
                else:
                    assert prop in cols[e], (f, prop)


def test_csv_headers_match_the_model(built):
    for t, (file, cs) in pbip.CSV_TABLES.items():
        with open(built[2] / "data" / file) as fh:
            assert next(csv.reader(fh)) == [c for c, _ in cs], t


def test_every_measure_is_documented():
    for t, ms in pbip.MEASURES.items():
        for name, dax, fmt, folder, desc in ms:
            assert desc and folder, name
    assert not any("—" in d for _, ms in pbip.MEASURES.items() for *_, d in ms)
