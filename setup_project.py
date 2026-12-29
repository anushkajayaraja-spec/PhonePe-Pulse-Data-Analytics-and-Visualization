"""Run once: python setup_project.py  -> creates the full PhonePe project folder here."""
import os
FILES = {}
FILES['requirements.txt'] = r'''pandas>=2.0
numpy>=1.24
sqlalchemy>=2.0
pymysql>=1.1
'''
FILES['.gitignore'] = r'''data/raw/
data/clean/
__pycache__/
*.pyc
.env
.venv/
'''
FILES['README.md'] = r'''# PhonePe Pulse - Data Visualization and Exploration

End-to-end analytics project: PhonePe Pulse JSON -> Python (Pandas) -> clean CSV -> MySQL -> Power BI (DAX).

## Folder structure
```
data/raw/      <- put the PhonePe Pulse data here (not committed)
data/clean/    <- generated CSVs (not committed)
scripts/       01_inspect_dataset.py, 02_etl_clean.py, 03_load_mysql.py
sql/           01_schema.sql, 02_analysis_queries.sql
powerbi/       dax_measures.md (model, relationships, measures, slicers)
tests/         make_synthetic_sample.py (random fake data for testing scripts only)
```

## How to run
1. Install Python 3.10+ and run `pip install -r requirements.txt`
2. Download the dataset (PhonePe Pulse GitHub repo `PhonePe/pulse`, or your Drive folder) into `data/raw/`
3. `python scripts/01_inspect_dataset.py --root data/raw`  (see what the data contains)
4. `python scripts/02_etl_clean.py --root data/raw --out data/clean`  (read `data/clean/etl_report.txt`)
5. Install MySQL 8, then `python scripts/03_load_mysql.py --user root --password YOUR_PASSWORD`
6. Run `sql/02_analysis_queries.sql` in MySQL Workbench
7. Open Power BI Desktop and follow `powerbi/dax_measures.md`

## Data notes
- Country-level aggregated files are used only to validate state totals (avoids double counting).
- Region (North/South/...) is a mapping defined in the script, not part of the PhonePe data.
- Registered users are snapshots; see the validation line in `etl_report.txt` before aggregating.

## Status
- Python scripts: ETL tested only on a small synthetic sample; not yet run on the real dataset.
- MySQL load script and SQL queries: not yet run against a database.
- Power BI dashboard: to be built in Power BI Desktop (no .pbix included yet).
'''
FILES['scripts/01_inspect_dataset.py'] = r'''"""Step 1 - Look at the raw PhonePe Pulse JSON files BEFORE processing.

Run:  python scripts/01_inspect_dataset.py --root data/raw
Prints: how many JSON files per folder type, and the JSON keys really present.
Nothing is assumed - this tells you what your dataset contains.
"""
import argparse, json, os
from collections import defaultdict

ap = argparse.ArgumentParser()
ap.add_argument("--root", default="data/raw", help="folder containing the PhonePe data")
root = ap.parse_args().root

counts = defaultdict(int)
keys = defaultdict(set)
bad = 0
for dirpath, _, files in os.walk(root):
    for f in files:
        if not f.endswith(".json"):
            continue
        parts = os.path.relpath(dirpath, root).replace("\\", "/").split("/")
        tag = "/".join(p for p in parts if p in ("aggregated", "map", "top", "transaction", "user", "hover"))
        tag += " (state-level)" if "state" in parts else " (country-level)"
        try:
            with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                d = json.load(fh).get("data")
        except Exception:
            bad += 1
            continue
        counts[tag] += 1
        if isinstance(d, dict):
            keys[tag].update(d.keys())

if not counts:
    print("No JSON files found. Check --root path.")
for tag in sorted(counts):
    print(f"{tag}: {counts[tag]} files | keys inside 'data': {sorted(keys[tag])}")
print(f"Unreadable JSON files: {bad}")
'''
FILES['scripts/02_etl_clean.py'] = r'''"""Step 2 - Extract, clean, validate and write Power BI / SQL ready CSV files.

Run:  python scripts/02_etl_clean.py --root data/raw --out data/clean
"""
import argparse, json, os, re
import numpy as np
import pandas as pd

GROUPS = {"aggregated", "map", "top"}

REGION = {
    "North": ["Delhi", "Haryana", "Himachal Pradesh", "Jammu & Kashmir", "Ladakh", "Punjab",
              "Rajasthan", "Uttarakhand", "Uttar Pradesh", "Chandigarh"],
    "South": ["Andhra Pradesh", "Karnataka", "Kerala", "Tamil Nadu", "Telangana", "Puducherry", "Lakshadweep"],
    "East": ["Bihar", "Jharkhand", "Odisha", "West Bengal", "Andaman & Nicobar Islands"],
    "West": ["Goa", "Gujarat", "Maharashtra", "Dadra & Nagar Haveli & Daman & Diu"],
    "Central": ["Chhattisgarh", "Madhya Pradesh"],
    "Northeast": ["Arunachal Pradesh", "Assam", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Sikkim", "Tripura"],
}
STATE_REGION = {s: r for r, lst in REGION.items() for s in lst}
STATE_REGION["India"] = "National"

ALIASES = {
    "dadra & nagar haveli": "Dadra & Nagar Haveli & Daman & Diu",
    "daman & diu": "Dadra & Nagar Haveli & Daman & Diu",
    "dadra and nagar haveli": "Dadra & Nagar Haveli & Daman & Diu",
    "dadra and nagar haveli and daman and diu": "Dadra & Nagar Haveli & Daman & Diu",
    "andaman and nicobar islands": "Andaman & Nicobar Islands",
    "jammu and kashmir": "Jammu & Kashmir",
    "orissa": "Odisha",
    "pondicherry": "Puducherry",
}


# ---------- name standardisation ----------
def std_state(s):
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return None
    k = re.sub(r"\s+", " ", str(s).replace("-", " ").strip().lower())
    if k in ALIASES:
        return ALIASES[k]
    return k.title()


def std_district(s):
    if s is None or (isinstance(s, float) and np.isnan(s)):
        return None
    k = re.sub(r"\s+", " ", str(s).replace("-", " ").strip().lower())
    k = re.sub(r"\s+district$", "", k)
    return k.title()


# ---------- path + JSON parsing ----------
def parse_path(root, fp):
    parts = os.path.relpath(fp, root).replace("\\", "/").split("/")
    gi = next((i for i, p in enumerate(parts) if p in GROUPS), None)
    if gi is None or gi + 1 >= len(parts) or parts[gi + 1] not in ("transaction", "user"):
        return None
    try:
        year = int(parts[-2])
        quarter = int(os.path.splitext(parts[-1])[0])
    except ValueError:
        return None
    state = None
    if "state" in parts[gi:]:
        si = parts.index("state", gi)
        if si + 1 < len(parts):
            state = parts[si + 1]
    return parts[gi], parts[gi + 1], state, year, quarter


def p_agg_txn(d, b):
    for t in d.get("transactionData") or []:
        for pi in t.get("paymentInstruments") or []:
            yield {**b, "category": t.get("name"), "instrument_type": pi.get("type"),
                   "txn_count": pi.get("count"), "txn_amount": pi.get("amount")}


def p_agg_user(d, b):
    a = d.get("aggregated") or {}
    if a:
        yield "agg_user", {**b, "registered_users": a.get("registeredUsers"), "app_opens": a.get("appOpens")}
    for u in d.get("usersByDevice") or []:
        yield "agg_user_device", {**b, "brand": u.get("brand"), "device_count": u.get("count"),
                                  "device_pct": u.get("percentage")}


def p_map_txn(d, b):
    for h in d.get("hoverDataList") or []:
        for m in h.get("metric") or []:
            yield {**b, "district": h.get("name"), "category": m.get("type"),
                   "txn_count": m.get("count"), "txn_amount": m.get("amount")}


def p_map_user(d, b):
    for name, m in (d.get("hoverData") or {}).items():
        yield {**b, "district": name, "registered_users": m.get("registeredUsers"),
               "app_opens": m.get("appOpens")}


def p_top_txn(d, b):
    for lvl in ("states", "districts", "pincodes"):
        for e in d.get(lvl) or []:
            m = e.get("metric") or {}
            yield {**b, "entity_level": lvl[:-1], "entity_name": e.get("entityName"),
                   "instrument_type": m.get("type"), "txn_count": m.get("count"), "txn_amount": m.get("amount")}


def p_top_user(d, b):
    for lvl in ("states", "districts", "pincodes"):
        for e in d.get(lvl) or []:
            yield {**b, "entity_level": lvl[:-1], "entity_name": e.get("name"),
                   "registered_users": e.get("registeredUsers")}


def extract(root):
    t = {k: [] for k in ["agg_transaction", "agg_user", "agg_user_device", "map_transaction",
                         "map_user", "top_transaction", "top_user"]}
    stats = {"files": 0, "bad_json": 0, "skipped_path": 0, "skipped_country_map": 0}
    for dirpath, _, files in os.walk(root):
        for f in files:
            if not f.endswith(".json"):
                continue
            fp = os.path.join(dirpath, f)
            info = parse_path(root, fp)
            if info is None:
                stats["skipped_path"] += 1
                continue
            group, kind, state, year, q = info
            try:
                with open(fp, encoding="utf-8") as fh:
                    d = json.load(fh).get("data")
            except Exception:
                stats["bad_json"] += 1
                continue
            if not isinstance(d, dict):
                stats["bad_json"] += 1
                continue
            stats["files"] += 1
            b = {"state": state, "year": year, "quarter": q}
            if group == "aggregated" and kind == "transaction":
                t["agg_transaction"] += list(p_agg_txn(d, b))
            elif group == "aggregated" and kind == "user":
                for name, row in p_agg_user(d, b):
                    t[name].append(row)
            elif group == "map" and kind == "transaction":
                if state is None:
                    stats["skipped_country_map"] += 1
                    continue
                t["map_transaction"] += list(p_map_txn(d, b))
            elif group == "map" and kind == "user":
                if state is None:
                    stats["skipped_country_map"] += 1
                    continue
                t["map_user"] += list(p_map_user(d, b))
            elif group == "top" and kind == "transaction":
                t["top_transaction"] += list(p_top_txn(d, b))
            elif group == "top" and kind == "user":
                t["top_user"] += list(p_top_user(d, b))
    return t, stats


# ---------- cleaning ----------
KEYS = {
    "agg_transaction": ["state", "date_key", "category", "instrument_type"],
    "agg_user": ["state", "date_key"],
    "agg_user_device": ["state", "date_key", "brand"],
    "map_transaction": ["state", "district", "date_key", "category"],
    "map_user": ["state", "district", "date_key"],
    "top_transaction": ["state", "date_key", "entity_level", "entity_name", "instrument_type"],
    "top_user": ["state", "date_key", "entity_level", "entity_name"],
}
NUM_INT = ["txn_count", "registered_users", "app_opens", "device_count"]
NUM_FLOAT = ["txn_amount", "device_pct"]


def clean(name, rows, report):
    df = pd.DataFrame(rows)
    if df.empty:
        report.append(f"[WARN] {name}: no rows extracted")
        return df
    is_top = name.startswith("top_")
    n0 = len(df)
    df["state"] = df["state"].map(std_state)
    if is_top:
        df["state"] = df["state"].fillna("India")        # country-level top lists
        df["entity_name"] = np.where(df["entity_level"] == "state",
                                     df["entity_name"].map(std_state),
                                     np.where(df["entity_level"] == "district",
                                              df["entity_name"].map(std_district), df["entity_name"]))
    else:
        df = df[df["state"].notna()]
    if "district" in df:
        df["district"] = df["district"].map(std_district)
    df["year"] = df["year"].astype(int)
    df["quarter"] = df["quarter"].astype(int)
    df["date_key"] = df["year"] * 10 + df["quarter"]
    for c in NUM_INT:
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in NUM_FLOAT:
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in df.columns:
        if pd.api.types.is_string_dtype(df[c]):
            df[c] = df[c].str.strip()
    metric_cols = [c for c in NUM_INT + NUM_FLOAT if c in df]
    df = df.dropna(subset=KEYS[name])
    n_null_metric = int(df[metric_cols].isna().any(axis=1).sum())
    df[metric_cols] = df[metric_cols].fillna(0)       # a missing count/amount is treated as 0 and reported
    for c in NUM_INT:
        if c in df:
            df[c] = df[c].round().astype("int64")
    n1 = len(df)
    df = df.drop_duplicates(subset=KEYS[name], keep="first")
    # negative values are invalid for counts/amounts
    neg = int((df[metric_cols] < 0).any(axis=1).sum())
    df = df[~(df[metric_cols] < 0).any(axis=1)]
    report.append(f"{name}: raw={n0} after_null_key_drop={n1} final={len(df)} "
                  f"dup_removed={n1 - len(df) - neg} metric_nulls_set_to_0={n_null_metric} negative_removed={neg}")
    cols = ["state"] + [c for c in ["district"] if c in df] + ["year", "quarter", "date_key"] + \
           [c for c in df.columns if c not in ("state", "district", "year", "quarter", "date_key")]
    return df[cols].sort_values(KEYS[name]).reset_index(drop=True)


def build_dim_date(frames):
    keys = pd.concat([f[["year", "quarter"]] for f in frames if not f.empty]).drop_duplicates()
    y0, q0 = keys.sort_values(["year", "quarter"]).iloc[0]
    y1, q1 = keys.sort_values(["year", "quarter"]).iloc[-1]
    rng = pd.period_range(f"{y0}Q{q0}", f"{y1}Q{q1}", freq="Q")   # full range => missing periods are visible
    d = pd.DataFrame({"period": rng})
    d["year"] = d["period"].dt.year
    d["quarter"] = d["period"].dt.quarter
    d["date_key"] = d["year"] * 10 + d["quarter"]
    d["quarter_label"] = "Q" + d["quarter"].astype(str)
    d["period_label"] = d["year"].astype(str) + " Q" + d["quarter"].astype(str)
    d["quarter_end_date"] = d["period"].dt.end_time.dt.normalize().dt.date
    d["period_index"] = np.arange(1, len(d) + 1)
    return d.drop(columns="period")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="data/raw")
    ap.add_argument("--out", default="data/clean")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    raw, stats = extract(a.root)
    report = [f"Extraction stats: {stats}"]
    if stats["files"] == 0:
        raise SystemExit("No usable JSON files found. Run 01_inspect_dataset.py and check --root.")

    # country-level aggregated transactions are kept only for validation (they would double count)
    country_txn = []
    for dirpath, _, files in os.walk(a.root):
        for f in files:
            if f.endswith(".json"):
                info = parse_path(a.root, os.path.join(dirpath, f))
                if info and info[0] == "aggregated" and info[1] == "transaction" and info[2] is None:
                    try:
                        with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                            d = json.load(fh)["data"]
                        country_txn += list(p_agg_txn(d, {"state": None, "year": info[3], "quarter": info[4]}))
                    except Exception:
                        pass

    clean_tables = {n: clean(n, r, report) for n, r in raw.items()}
    present = [f for f in clean_tables.values() if not f.empty]

    dim_date = build_dim_date(present)
    states = sorted(set().union(*[set(f["state"]) for f in present]))
    dim_state = pd.DataFrame({"state": states})
    dim_state["region"] = dim_state["state"].map(STATE_REGION).fillna("Unmapped")
    unmapped = dim_state.loc[dim_state["region"] == "Unmapped", "state"].tolist()
    if unmapped:
        report.append(f"[WARN] states without region mapping (edit STATE_REGION): {unmapped}")

    # ---- validation ----
    at = clean_tables["agg_transaction"]
    if not at.empty and country_txn:
        c = pd.DataFrame(country_txn)
        c["date_key"] = c["year"] * 10 + c["quarter"]
        c = c.groupby("date_key")["txn_count"].sum()
        s = at.groupby("date_key")["txn_count"].sum()
        diff = (s - c).dropna()
        pct = (diff.abs() / c.loc[diff.index]).max() * 100
        report.append(f"VALIDATION state-sum vs country totals (txn_count): max difference = {pct:.4f}%")
    missing = sorted(set(dim_date["date_key"]) - set(at["date_key"])) if not at.empty else []
    report.append(f"VALIDATION missing quarters in agg_transaction: {missing if missing else 'none'}")
    au = clean_tables["agg_user"]
    if not au.empty:
        g = au.sort_values("date_key").groupby("state")["registered_users"]
        mono = bool(g.apply(lambda x: x.is_monotonic_increasing).all())
        report.append(f"VALIDATION registered_users non-decreasing over time for every state: {mono} "
                      f"(if False, treat users as per-quarter figures, not cumulative)")
    for n, f in clean_tables.items():
        if not f.empty:
            bad = set(f["state"]) - set(states)
            if bad:
                report.append(f"[WARN] {n}: states not in dim_state: {bad}")

    for n, f in clean_tables.items():
        if not f.empty:
            f.to_csv(os.path.join(a.out, f"{n}.csv"), index=False)
    dim_date.to_csv(os.path.join(a.out, "dim_date.csv"), index=False)
    dim_state.to_csv(os.path.join(a.out, "dim_state.csv"), index=False)
    with open(os.path.join(a.out, "etl_report.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(report))
    print("\n".join(report))
    print(f"\nCSV files written to: {a.out}")


if __name__ == "__main__":
    main()
'''
FILES['scripts/03_load_mysql.py'] = r'''"""Step 3 - Create the MySQL database and load the clean CSV files.

Run:  python scripts/03_load_mysql.py --user root --password YOUR_PASSWORD
(Needs MySQL 8 running. Tables are created from sql/01_schema.sql)
"""
import argparse, os
import pandas as pd
from sqlalchemy import create_engine, text

ap = argparse.ArgumentParser()
ap.add_argument("--host", default="localhost")
ap.add_argument("--port", default="3306")
ap.add_argument("--user", default="root")
ap.add_argument("--password", default=os.environ.get("MYSQL_PWD", ""))
ap.add_argument("--db", default="phonepe_pulse")
ap.add_argument("--clean", default="data/clean")
a = ap.parse_args()

root_engine = create_engine(f"mysql+pymysql://{a.user}:{a.password}@{a.host}:{a.port}/")
with open("sql/01_schema.sql", encoding="utf-8") as f:
    stmts = [s.strip() for s in f.read().split(";") if s.strip()]
with root_engine.begin() as c:
    for s in stmts:
        c.execute(text(s))
print("Schema created.")

engine = create_engine(f"mysql+pymysql://{a.user}:{a.password}@{a.host}:{a.port}/{a.db}")
order = ["dim_state", "dim_date", "agg_transaction", "agg_user", "agg_user_device",
         "map_transaction", "map_user", "top_transaction", "top_user"]
for t in order:
    fp = os.path.join(a.clean, f"{t}.csv")
    if not os.path.exists(fp):
        print(f"skip {t} (no CSV)")
        continue
    df = pd.read_csv(fp)
    df.to_sql(t, engine, if_exists="append", index=False, chunksize=5000, method="multi")
    print(f"loaded {t}: {len(df)} rows")
print("Done.")
'''
FILES['sql/01_schema.sql'] = r'''DROP DATABASE IF EXISTS phonepe_pulse;
CREATE DATABASE phonepe_pulse CHARACTER SET utf8mb4;
USE phonepe_pulse;
CREATE TABLE dim_state (
  state VARCHAR(80) PRIMARY KEY,
  region VARCHAR(20) NOT NULL
);
CREATE TABLE dim_date (
  date_key INT PRIMARY KEY,
  year INT NOT NULL,
  quarter INT NOT NULL,
  quarter_label VARCHAR(2) NOT NULL,
  period_label VARCHAR(10) NOT NULL,
  quarter_end_date DATE NOT NULL,
  period_index INT NOT NULL
);
CREATE TABLE agg_transaction (
  state VARCHAR(80), year INT, quarter INT, date_key INT,
  category VARCHAR(80), instrument_type VARCHAR(40),
  txn_count BIGINT, txn_amount DOUBLE,
  PRIMARY KEY (state, date_key, category, instrument_type),
  FOREIGN KEY (state) REFERENCES dim_state(state),
  FOREIGN KEY (date_key) REFERENCES dim_date(date_key)
);
CREATE TABLE agg_user (
  state VARCHAR(80), year INT, quarter INT, date_key INT,
  registered_users BIGINT, app_opens BIGINT,
  PRIMARY KEY (state, date_key),
  FOREIGN KEY (state) REFERENCES dim_state(state),
  FOREIGN KEY (date_key) REFERENCES dim_date(date_key)
);
CREATE TABLE agg_user_device (
  state VARCHAR(80), year INT, quarter INT, date_key INT,
  brand VARCHAR(60), device_count BIGINT, device_pct DOUBLE,
  PRIMARY KEY (state, date_key, brand),
  FOREIGN KEY (state) REFERENCES dim_state(state),
  FOREIGN KEY (date_key) REFERENCES dim_date(date_key)
);
CREATE TABLE map_transaction (
  state VARCHAR(80), district VARCHAR(120), year INT, quarter INT, date_key INT,
  category VARCHAR(40), txn_count BIGINT, txn_amount DOUBLE,
  PRIMARY KEY (state, district, date_key, category),
  FOREIGN KEY (state) REFERENCES dim_state(state),
  FOREIGN KEY (date_key) REFERENCES dim_date(date_key)
);
CREATE TABLE map_user (
  state VARCHAR(80), district VARCHAR(120), year INT, quarter INT, date_key INT,
  registered_users BIGINT, app_opens BIGINT,
  PRIMARY KEY (state, district, date_key),
  FOREIGN KEY (state) REFERENCES dim_state(state),
  FOREIGN KEY (date_key) REFERENCES dim_date(date_key)
);
CREATE TABLE top_transaction (
  state VARCHAR(80), year INT, quarter INT, date_key INT,
  entity_level VARCHAR(10), entity_name VARCHAR(120), instrument_type VARCHAR(40),
  txn_count BIGINT, txn_amount DOUBLE,
  PRIMARY KEY (state, date_key, entity_level, entity_name, instrument_type),
  FOREIGN KEY (state) REFERENCES dim_state(state),
  FOREIGN KEY (date_key) REFERENCES dim_date(date_key)
);
CREATE TABLE top_user (
  state VARCHAR(80), year INT, quarter INT, date_key INT,
  entity_level VARCHAR(10), entity_name VARCHAR(120), registered_users BIGINT,
  PRIMARY KEY (state, date_key, entity_level, entity_name),
  FOREIGN KEY (state) REFERENCES dim_state(state),
  FOREIGN KEY (date_key) REFERENCES dim_date(date_key)
)
'''
FILES['sql/02_analysis_queries.sql'] = r'''USE phonepe_pulse;

-- ===== BASIC =====
-- 1. Overall totals
SELECT SUM(txn_count) AS total_txns, SUM(txn_amount) AS total_amount,
       SUM(txn_amount)/SUM(txn_count) AS avg_txn_value
FROM agg_transaction;

-- 2. Year-wise transactions
SELECT year, SUM(txn_count) AS txns, SUM(txn_amount) AS amount
FROM agg_transaction GROUP BY year ORDER BY year;

-- 3. Transactions by category
SELECT category, SUM(txn_count) AS txns, SUM(txn_amount) AS amount
FROM agg_transaction GROUP BY category ORDER BY txns DESC;

-- ===== TOP / BOTTOM STATES =====
-- 4. Top 10 states by transaction count
SELECT state, SUM(txn_count) AS txns, SUM(txn_amount) AS amount
FROM agg_transaction GROUP BY state ORDER BY txns DESC LIMIT 10;

-- 5. Top 10 states by transaction value
SELECT state, SUM(txn_amount) AS amount
FROM agg_transaction GROUP BY state ORDER BY amount DESC LIMIT 10;

-- 6. Bottom 10 states by transaction count
SELECT state, SUM(txn_count) AS txns
FROM agg_transaction GROUP BY state ORDER BY txns ASC LIMIT 10;

-- ===== JOINS =====
-- 7. Region-wise transactions (JOIN with dim_state)
SELECT s.region, SUM(t.txn_count) AS txns, SUM(t.txn_amount) AS amount
FROM agg_transaction t JOIN dim_state s ON s.state = t.state
GROUP BY s.region ORDER BY txns DESC;

-- 8. Quarter-wise activity across all years (JOIN with dim_date)
SELECT d.quarter_label, SUM(t.txn_count) AS txns
FROM agg_transaction t JOIN dim_date d ON d.date_key = t.date_key
GROUP BY d.quarter_label ORDER BY txns DESC;

-- 9. Top 10 districts by transaction count
SELECT state, district, SUM(txn_count) AS txns, SUM(txn_amount) AS amount
FROM map_transaction GROUP BY state, district ORDER BY txns DESC LIMIT 10;

-- 10. Transactions per registered user, per state & year (latest quarter of each year for users)
SELECT t.state, t.year, t.txns, u.registered_users, t.txns / u.registered_users AS txns_per_user
FROM (SELECT state, year, SUM(txn_count) AS txns FROM agg_transaction GROUP BY state, year) t
JOIN agg_user u
  ON u.state = t.state AND u.year = t.year
 AND u.quarter = (SELECT MAX(quarter) FROM agg_user x WHERE x.state = u.state AND x.year = u.year)
ORDER BY t.year, txns_per_user DESC;

-- ===== ADVANCED (MySQL 8 window functions) =====
-- 11. Year-over-year growth % per state
WITH y AS (SELECT state, year, SUM(txn_count) AS txns FROM agg_transaction GROUP BY state, year)
SELECT state, year, txns,
       ROUND(100*(txns - LAG(txns) OVER (PARTITION BY state ORDER BY year))
             / NULLIF(LAG(txns) OVER (PARTITION BY state ORDER BY year),0), 2) AS yoy_pct
FROM y ORDER BY state, year;

-- 12. Quarter-over-quarter growth % (India)
WITH q AS (SELECT date_key, SUM(txn_count) AS txns FROM agg_transaction GROUP BY date_key)
SELECT date_key, txns,
       ROUND(100*(txns - LAG(txns) OVER (ORDER BY date_key))/NULLIF(LAG(txns) OVER (ORDER BY date_key),0),2) AS qoq_pct
FROM q ORDER BY date_key;

-- 13. Rank of states inside each year
SELECT year, state, SUM(txn_count) AS txns,
       RANK() OVER (PARTITION BY year ORDER BY SUM(txn_count) DESC) AS rnk
FROM agg_transaction GROUP BY year, state ORDER BY year, rnk;

-- 14. Contribution % of each state to India total
SELECT state, SUM(txn_count) AS txns,
       ROUND(100*SUM(txn_count)/SUM(SUM(txn_count)) OVER (),2) AS contribution_pct
FROM agg_transaction GROUP BY state ORDER BY txns DESC;

-- 15. Top device brands by users
SELECT brand, SUM(device_count) AS users FROM agg_user_device GROUP BY brand ORDER BY users DESC LIMIT 10;
'''
FILES['powerbi/dax_measures.md'] = r'''# Power BI model + DAX

## 1. Load data
Home > Get data > Text/CSV: load every file from `data/clean/` (dim_state, dim_date, agg_*, map_*, top_*).
In Power Query set Data type: `txn_amount`, `device_pct` = Decimal; counts/users = Whole number; `quarter_end_date` = Date.

## 2. Relationships (Model view, all Many-to-One, single direction from dim to fact)
- `dim_state[state]` 1 -> * `agg_transaction[state]`, `agg_user`, `agg_user_device`, `map_transaction`, `map_user`, `top_transaction`, `top_user`
- `dim_date[date_key]` 1 -> * same seven fact tables on `date_key`
- Sort `dim_date[period_label]` by `dim_date[period_index]`.
- Set `dim_state[state]` Data category = *State or Province* (for map visuals). `map_*[district]` = *County* is NOT reliable for India; use the table/bar for districts, or a Shape map.

## 3. Measures (create in a table called `_Measures`)
```DAX
Total Transactions = SUM ( agg_transaction[txn_count] )

Total Transaction Amount = SUM ( agg_transaction[txn_amount] )

Average Transaction Value = DIVIDE ( [Total Transaction Amount], [Total Transactions] )

-- Users are a SNAPSHOT per quarter. Never SUM across quarters.
-- Check etl_report.txt: if "registered_users non-decreasing" = True the values are cumulative, so use the latest period in context.
Total Users =
VAR LastKey = CALCULATE ( MAX ( agg_user[date_key] ), ALLSELECTED ( dim_date ) )
RETURN CALCULATE ( SUM ( agg_user[registered_users] ), dim_date[date_key] = LastKey )

App Opens (latest period) =
VAR LastKey = CALCULATE ( MAX ( agg_user[date_key] ), ALLSELECTED ( dim_date ) )
RETURN CALCULATE ( SUM ( agg_user[app_opens] ), dim_date[date_key] = LastKey )

-- Previous quarter / same quarter last year use period_index, so Q1 -> previous Q4 works correctly
Txns Prev Quarter =
VAR i = MAX ( dim_date[period_index] )
RETURN CALCULATE ( [Total Transactions], ALL ( dim_date ), dim_date[period_index] = i - 1 )

Txns Same Quarter LY =
VAR i = MAX ( dim_date[period_index] )
RETURN CALCULATE ( [Total Transactions], ALL ( dim_date ), dim_date[period_index] = i - 4 )

QoQ Growth % = DIVIDE ( [Total Transactions] - [Txns Prev Quarter], [Txns Prev Quarter] )

YoY Growth % = DIVIDE ( [Total Transactions] - [Txns Same Quarter LY], [Txns Same Quarter LY] )

-- Year-level growth (use with Year on the axis)
Transaction Growth % =
VAR y = MAX ( dim_date[year] )
VAR Prev = CALCULATE ( [Total Transactions], ALL ( dim_date ), dim_date[year] = y - 1 )
RETURN DIVIDE ( [Total Transactions] - Prev, Prev )

-- CAGR over the selected FULL calendar years (only meaningful if first/last year are complete)
CAGR =
VAR FirstY = CALCULATE ( MIN ( dim_date[year] ), ALLSELECTED ( dim_date ) )
VAR LastY  = CALCULATE ( MAX ( dim_date[year] ), ALLSELECTED ( dim_date ) )
VAR V0 = CALCULATE ( [Total Transactions], ALL ( dim_date ), dim_date[year] = FirstY )
VAR V1 = CALCULATE ( [Total Transactions], ALL ( dim_date ), dim_date[year] = LastY )
VAR N  = LastY - FirstY
RETURN IF ( N > 0 && V0 > 0, POWER ( DIVIDE ( V1, V0 ), 1 / N ) - 1 )

Transaction Contribution % =
DIVIDE ( [Total Transactions], CALCULATE ( [Total Transactions], ALLSELECTED ( dim_state ) ) )

State Rank = RANKX ( ALLSELECTED ( dim_state[state] ), [Total Transactions], , DESC, Dense )

Is Top 10 State = IF ( [State Rank] <= 10, 1, 0 )   -- put in visual filter = 1
Is Bottom 10 State = IF ( [State Rank] > DISTINCTCOUNT ( dim_state[state] ) - 10, 1, 0 )
```
Top 10 can also be done with a visual-level filter: Filters pane > Top N > 10 > By value `Total Transactions`.

## 4. Ten dropdown slicers (Slicer > Format > Slicer settings > Style = Dropdown)
| # | Slicer field | Filters |
|---|---|---|
| 1 | dim_date[year] | all pages |
| 2 | dim_date[quarter_label] | all pages |
| 3 | dim_date[period_label] | all pages |
| 4 | dim_state[region] | all pages |
| 5 | dim_state[state] | all pages |
| 6 | map_transaction[district] | district visuals only |
| 7 | agg_transaction[category] | transaction page |
| 8 | agg_transaction[instrument_type] | transaction page |
| 9 | agg_user_device[brand] | user page (device visuals) |
| 10 | top_transaction[entity_level] | Top-entity visuals |
Optional 11: a *Field parameter* (Modeling > New parameter > Fields) to switch charts between Count and Amount.
Use **Sync slicers** (View > Sync slicers) for 1-5. A slicer only affects tables it is related to; district/brand slicers do not change KPI cards built on `agg_transaction` (they have no link to it) - this is a data-model fact, not a bug.
Reset button: Insert > Buttons > Clear all slicers (or a Bookmark of the unfiltered state).
'''
FILES['tests/make_synthetic_sample.py'] = r'''"""Builds a TINY SYNTHETIC folder in the PhonePe Pulse JSON layout, only to test the scripts.
The numbers are random and meaningless - never use them in reports.
Run: python tests/make_synthetic_sample.py tests/_sample"""
import json, os, random, sys
out = sys.argv[1] if len(sys.argv) > 1 else "tests/_sample"
random.seed(1)
states = {"kerala": ["kollam district", "thrissur"], "andaman-&-nicobar-islands": ["nicobars"]}
cats = ["Recharge & bill payments", "Peer-to-peer payments"]
def w(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump({"success": True, "data": obj}, open(path, "w"))
tot = {}
for y in (2019, 2020):
    for q in (1, 2):
        for s, ds in states.items():
            td, c_all = [], 0
            for c in cats:
                n = random.randint(100, 900); a = n * 10.5
                td.append({"name": c, "paymentInstruments": [{"type": "TOTAL", "count": n, "amount": a}]})
                tot.setdefault((y, q, c), [0, 0]); tot[(y, q, c)][0] += n; tot[(y, q, c)][1] += a
            b = f"{out}/data/aggregated/transaction/country/india/state/{s}/{y}/{q}.json"
            w(b, {"from": 0, "to": 1, "transactionData": td})
            w(f"{out}/data/aggregated/user/country/india/state/{s}/{y}/{q}.json",
              {"aggregated": {"registeredUsers": 1000 * (y - 2018) * q, "appOpens": 5000},
               "usersByDevice": [{"brand": "Xiaomi", "count": 400, "percentage": 0.4}, {"brand": "Samsung", "count": 600, "percentage": 0.6}]})
            w(f"{out}/data/map/transaction/hover/country/india/state/{s}/{y}/{q}.json",
              {"hoverDataList": [{"name": d, "metric": [{"type": "TOTAL", "count": 50, "amount": 500.0}]} for d in ds]})
            w(f"{out}/data/map/user/hover/country/india/state/{s}/{y}/{q}.json",
              {"hoverData": {d: {"registeredUsers": 70, "appOpens": 0} for d in ds}})
            w(f"{out}/data/top/transaction/country/india/state/{s}/{y}/{q}.json",
              {"districts": [{"entityName": ds[0], "metric": {"type": "TOTAL", "count": 9, "amount": 90.0}}], "pincodes": []})
            w(f"{out}/data/top/user/country/india/state/{s}/{y}/{q}.json",
              {"districts": [{"name": ds[0], "registeredUsers": 33}], "pincodes": []})
        td = [{"name": c, "paymentInstruments": [{"type": "TOTAL", "count": tot[(y, q, c)][0], "amount": tot[(y, q, c)][1]}]} for c in cats]
        w(f"{out}/data/aggregated/transaction/country/india/{y}/{q}.json", {"transactionData": td})
'''

for d in ["data/raw", "data/clean", "docs"]:
    os.makedirs(d, exist_ok=True)
for path, text in FILES.items():
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    print("created", path)
print("Done. Next: pip install -r requirements.txt")
