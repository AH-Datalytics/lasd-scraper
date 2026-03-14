#!/usr/bin/env python3
"""
LASD (Los Angeles County Sheriff) Power BI Crime Data Scraper

Two modes:
  python lasd-scraper.py backfill   → full 2017-present CSV
  python lasd-scraper.py scrape     → last 9 months only (appends/updates CSV)

Source: https://app.powerbigov.us/view?r=eyJrIjoiYjQwY2JjOTctNzdiZi00NzcyLWE1ODctODcyNWRhNTg3NTMzIiwidCI6IjEwOTEyODk2LWNkN2UtNDk2Yy1iYWYwLTZhNjY0NTkzYTE3NyJ9
"""

import requests, csv, sys, json
from datetime import datetime, timedelta

API_URL = "https://wabi-us-gov-iowa-api.analysis.usgovcloudapi.net/public/reports/querydata?synchronous=true"
RESOURCE_KEY = "b40cbc97-77bf-4772-a587-8725da587533"
MODEL_ID = "771694"
OUTPUT_CSV = "lasd_crime_data.csv"

HEADERS = {
    "Content-Type": "application/json",
    "X-PowerBI-ResourceKey": RESOURCE_KEY,
}

# A_CATEGORY_DE code → (UCR class, subcategory)
# From Ret_A_Cat lookup table in the Power BI model
CRIME_CODES = {
    11: ("Criminal Homicide", "Murder"),
    12: ("Criminal Homicide", "Manslaughter"),
    21: ("Rape", "Rape by force"),
    22: ("Rape", "Attempted forcible rape"),
    31: ("Robbery", "Firearm"),
    32: ("Robbery", "Knife/cutting instrument"),
    33: ("Robbery", "Other dangerous weapon"),
    34: ("Robbery", "Strong-arm"),
    41: ("Aggravated Assault", "Firearm"),
    42: ("Aggravated Assault", "Knife/cutting instrument"),
    43: ("Aggravated Assault", "Other dangerous weapon"),
    44: ("Aggravated Assault", "Hands/feet"),
    45: ("Assault", "Other assaults-simple"),
    51: ("Burglary", "Forcible entry"),
    52: ("Burglary", "Unlawful entry-No force"),
    53: ("Burglary", "Attempted forcible entry"),
    60: ("Larceny-Theft", "Larceny-Theft"),
    71: ("Motor Vehicle Theft", "Autos"),
    72: ("Motor Vehicle Theft", "Trucks and buses"),
    73: ("Motor Vehicle Theft", "Other vehicles"),
}


def build_query(year_from, year_to):
    """Query monthly crime counts for a range of years."""
    return {
        "version": "1.0.0",
        "queries": [{
            "Query": {
                "Commands": [{
                    "SemanticQueryDataShapeCommand": {
                        "Query": {
                            "Version": 2,
                            "From": [
                                {"Name": "o", "Entity": "Offenses", "Type": 0},
                                {"Name": "c", "Entity": "Calendar", "Type": 0}
                            ],
                            "Select": [
                                {"Column": {"Expression": {"SourceRef": {"Source": "c"}}, "Property": "Year"}, "Name": "year"},
                                {"Column": {"Expression": {"SourceRef": {"Source": "c"}}, "Property": "MonthNumber"}, "Name": "month"},
                                {"Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "A_CATEGORY_DE"}, "Name": "cat"},
                                {"Aggregation": {"Expression": {"Column": {"Expression": {"SourceRef": {"Source": "o"}}, "Property": "ACT_OFFENSES"}}, "Function": 0}, "Name": "cnt"}
                            ],
                            "Where": [
                                {"Condition": {"Comparison": {
                                    "ComparisonKind": 2,  # >=
                                    "Left": {"Column": {"Expression": {"SourceRef": {"Source": "c"}}, "Property": "Year"}},
                                    "Right": {"Literal": {"Value": f"{year_from}L"}}
                                }}},
                                {"Condition": {"Comparison": {
                                    "ComparisonKind": 4,  # <=
                                    "Left": {"Column": {"Expression": {"SourceRef": {"Source": "c"}}, "Property": "Year"}},
                                    "Right": {"Literal": {"Value": f"{year_to}L"}}
                                }}}
                            ]
                        },
                        "Binding": {
                            "Primary": {"Groupings": [
                                {"Projections": [0]},
                                {"Projections": [1]},
                                {"Projections": [2, 3]}
                            ]},
                            "DataReduction": {"DataVolume": 6, "Primary": {"Top": {"Count": 50000}}},
                            "Version": 1
                        },
                        "ExecutionMetricsKind": 1
                    }
                }]
            },
            "QueryId": "",
            "ApplicationContext": {
                "DatasetId": "42f4e18c-3a3d-4c09-8f41-a17a0356d894",
                "Sources": [{"ReportId": "e2b7bf10-ba2d-4c8f-a6cf-86f94961f073", "VisualId": ""}]
            }
        }],
        "modelId": MODEL_ID
    }


def parse_dsr(dsr):
    """
    Parse nested DSR hierarchy: Year (DM0) → Month (DM1) → CrimeCode (DM2)

    Structure: DM0[].M[].DM1[].M[].DM2[] where M arrays wrap child levels.
    Leaf DM2 nodes have C=[code, count] pairs.
    Grouping values use G0/G1/G2 at their respective levels.
    """
    rows = []
    ph = dsr.get("PH", [])
    if not ph:
        return rows

    year_nodes = ph[0].get("DM0", [])
    prev_year = None

    for yn in year_nodes:
        if "G0" in yn:
            prev_year = yn["G0"]
        year = prev_year

        # Month nodes are inside M array wrappers
        for m_wrapper in yn.get("M", []):
            month_nodes = m_wrapper.get("DM1", [])
            prev_month = None

            for mn in month_nodes:
                if "G1" in mn:
                    prev_month = mn["G1"]
                elif "G0" in mn:
                    prev_month = mn["G0"]
                month = prev_month

                # Crime nodes are inside M array wrappers
                for m2_wrapper in mn.get("M", []):
                    crime_nodes = m2_wrapper.get("DM2", [])

                    for cn in crime_nodes:
                        c = cn.get("C", [])
                        if len(c) == 2:
                            code, count = c[0], c[1]
                            if year and month and code is not None and count is not None:
                                rows.append((year, month, code, count))

    return rows


def fetch_year_range(year_from, year_to):
    """Fetch and parse data for a year range."""
    print(f"  Fetching {year_from}-{year_to}...", end=" ", flush=True)
    query = build_query(year_from, year_to)
    resp = requests.post(API_URL, headers=HEADERS, json=query, timeout=120)
    resp.raise_for_status()
    data = resp.json()

    dsr = data["results"][0]["result"]["data"]["dsr"]["DS"][0]
    rows = parse_dsr(dsr)

    if not rows:
        debug_file = f"lasd_debug_{year_from}_{year_to}.json"
        with open(debug_file, "w") as f:
            json.dump(dsr, f, indent=2)
        print(f"0 rows! Debug saved to {debug_file}")
        return []

    print(f"{len(rows)} rows")
    return rows


def resolve_rows(raw_rows):
    """Convert (year, month, code, count) → (year, month, class, subcategory, count)."""
    resolved = []
    unknown_codes = set()
    for year, month, code, count in raw_rows:
        if code in CRIME_CODES:
            cls, subcat = CRIME_CODES[code]
            resolved.append((year, month, cls, subcat, count))
        else:
            unknown_codes.add(code)
            resolved.append((year, month, f"Unknown-{code}", f"Unknown-{code}", count))
    if unknown_codes:
        print(f"  Warning: unknown crime codes: {sorted(unknown_codes)}")
    return resolved


# ── Main entry points ──────────────────────────────────────────────────────

def backfill():
    """Full backfill: 2017-present → CSV"""
    print("LASD Crime Data Backfill")
    print("=" * 50)
    print(f"Fetching monthly data 2017-present...\n")

    all_rows = []
    current_year = datetime.now().year

    # Query in 2-year chunks to stay under data limits
    for start in range(2017, current_year + 1, 2):
        end = min(start + 1, current_year)
        raw = fetch_year_range(start, end)
        all_rows.extend(raw)

    resolved = resolve_rows(all_rows)
    resolved.sort(key=lambda r: (r[0], r[1], r[2], r[3]))

    write_csv(resolved)
    print(f"\nDone! {len(resolved)} total rows written to {OUTPUT_CSV}")

    # Print summary
    years = sorted(set(r[0] for r in resolved))
    print(f"Years: {min(years)}-{max(years)}")
    classes = sorted(set(r[2] for r in resolved))
    print(f"Crime classes: {', '.join(classes)}")


def scrape():
    """Scrape last 9 months → update CSV"""
    print("LASD Crime Data Scraper (last 9 months)")
    print("=" * 50)

    now = datetime.now()
    nine_months_ago = now - timedelta(days=270)
    year_from = nine_months_ago.year
    year_to = now.year
    month_cutoff = nine_months_ago.month

    print(f"Fetching data from {year_from}/{month_cutoff:02d} to present...\n")

    raw = fetch_year_range(year_from, year_to)
    resolved = resolve_rows(raw)

    # Filter to only last 9 months
    fresh = [(y, m, c, s, n) for y, m, c, s, n in resolved
             if (y > year_from) or (y == year_from and m >= month_cutoff)]

    # Load existing CSV and remove overlapping months
    existing = load_existing_csv()
    fresh_keys = {(r[0], r[1]) for r in fresh}
    kept = [r for r in existing if (r[0], r[1]) not in fresh_keys]

    all_rows = kept + fresh
    all_rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]))

    write_csv(all_rows)
    print(f"\nDone! {len(fresh)} fresh rows, {len(all_rows)} total in {OUTPUT_CSV}")


def load_existing_csv():
    """Load existing CSV into list of tuples."""
    rows = []
    try:
        with open(OUTPUT_CSV, "r", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append((
                    int(row["year"]),
                    int(row["month"]),
                    row["crime_class"],
                    row["subcategory"],
                    int(row["count"])
                ))
    except FileNotFoundError:
        pass
    return rows


def write_csv(rows):
    """Write rows to CSV."""
    with open(OUTPUT_CSV, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["year", "month", "crime_class", "subcategory", "count"])
        for year, month, cls, subcat, count in rows:
            writer.writerow([year, month, cls, subcat, count])


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "backfill"

    if mode == "backfill":
        backfill()
    elif mode == "scrape":
        scrape()
    else:
        print(f"Usage: python {sys.argv[0]} [backfill|scrape]")
        print("  backfill  - Full 2017-present download")
        print("  scrape    - Update last 9 months only")
        sys.exit(1)
