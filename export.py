"""Build everything and publish to the website: uv run python export.py

Writes data/ (CSV extract and answer key), build/pbip (the Power BI Project), the site's data JSON and the
downloadable PBIP zip. Every number the site shows comes from the Python mirror of the DAX measures.
"""

import json
import shutil
from pathlib import Path

import pandas as pd

from ledger import generate, mirror, pbip

ROOT = Path(__file__).parent
SITE = Path("/Users/user/Documents/lab/emmanuel-resume")
DATA_JSON = SITE / "src" / "data" / "dashboards" / "promise-ledger.json"
ZIP = SITE / "public" / "downloads" / "Promise_Ledger_PBIP.zip"
VINTAGES = ["2019Q1", "2019Q2", "2019Q3", "2019Q4", "2020Q1"]
MOB = list(range(1, 10))


def site_data(m: mirror.Model, key: dict) -> dict:
    port, flows = mirror.portfolio(m), mirror.year_flows(m)
    prom = mirror.promises(m)
    trans = mirror.transitions(m)
    matrix = [dict(prior=fb, total=row["_total"], **{tb: row[tb] / row["_total"] for tb in mirror.BUCKETS})
              for fb, row in trans.items()]
    e = mirror.ever_30(m)
    dictionary = [dict(name=n, table=t, folder=folder, format=fmt or "", description=desc, dax=dax)
                  for t, ms in pbip.MEASURES.items() for n, dax, fmt, folder, desc in ms]
    columns = [dict(name=n, table=t, description=desc, dax=dax) for t, cs in pbip.CALC_COLUMNS.items()
               for n, _, dax, desc in cs]
    sizes = dict(loans=len(m.loans), statements=len(m.statements), payments=len(m.payments),
                 contacts=len(m.contacts), borrowers=len(m.borrowers))
    return dict(
        lender=generate.LENDER, cutoff="2020-12-31", file=ZIP.name, sizes=sizes,
        kpi={**port, **flows, **prom, **mirror.roll_rates(m)},
        monthly=mirror.monthly(m), transitions=matrix, buckets=mirror.BUCKETS,
        vintages=[dict(vintage=v, values=[e[v][x] for x in MOB]) for v in VINTAGES], mob=MOB,
        byCollector=mirror.promises(m, "collector"), byChannel=mirror.promises(m, "channel"),
        checks=mirror.checks(m), dataQuality=mirror.data_quality(m),
        planted=dict(collectors=key["planted"]["collectors"],
                     channels={c: v["keep_factor"] for c, v in key["planted"]["channels"].items()}),
        dictionary=dictionary, calcColumns=columns,
        pages=[dict(id=p[0], title=p[1], visuals=[v["visual"]["visualType"] for v in p[3]]) for p in pbip.PAGES],
    )


def main():
    key = generate.build(ROOT / "data")
    out = pbip.write(ROOT / "build" / "Promise Ledger", ROOT / "data")
    m = mirror.load(ROOT / "data")
    DATA_JSON.parent.mkdir(parents=True, exist_ok=True)
    DATA_JSON.write_text(json.dumps(site_data(m, key), indent=1, default=float) + "\n")
    ZIP.parent.mkdir(parents=True, exist_ok=True)
    shutil.make_archive(str(ZIP.with_suffix("")), "zip", root_dir=out.parent, base_dir=out.name)
    k = site_data(m, key)["kpi"]
    print(f"wrote {DATA_JSON} and {ZIP} ({ZIP.stat().st_size / 1e6:.1f} MB)")
    print({x: (round(v, 4) if isinstance(v, float) else v) for x, v in k.items()})


if __name__ == "__main__":
    main()
