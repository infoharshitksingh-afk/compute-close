#!/usr/bin/env python3
"""
Monthly GPU compute close: usage + invoices + contracts -> classifier -> SQL -> Excel close pack.

    python computeclose.py example     # generates SYNTHETIC data and runs the close on it
    python computeclose.py setup       # asks where each data source lives, maps columns, writes config.yaml
    python computeclose.py validate    # loads every source and reports what it found
    python computeclose.py run         # runs the close for the last complete month (or --as-of 2026-11)
    python computeclose.py template    # rebuilds the blank workbook template from lib/workbook.py
"""

import argparse
import sys
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from lib import contract as C  # noqa: E402
from lib import sources  # noqa: E402

BANNER = "-" * 72


def ask(prompt, default=None, allow_empty=False):
    suffix = f" [{default}]" if default not in (None, "") else ""
    while True:
        v = input(f"{prompt}{suffix}: ").strip()
        if v:
            return v
        if default is not None:
            return default
        if allow_empty:
            return ""


def ask_choice(prompt, options, default=None):
    opts = "/".join(options)
    while True:
        v = ask(f"{prompt} ({opts})", default).lower()
        if v in options:
            return v
        print(f"  Please answer one of: {opts}")


def pick_column(field, cols, suggested, required):
    tag = "required" if required else "optional"
    print(f"    {field} ({tag})" + (f" -> suggested: {suggested}" if suggested else " -> no match found"))
    v = ask("      Enter to accept, another column name, or '-' for none", suggested) if suggested else \
        ask("      Column name (or '-' for none)", "-" if not required else None)
    if v == "-":
        return None
    while v not in cols:
        print(f"      '{v}' isn't a column. Columns: {', '.join(cols)}")
        v = ask("      Column name (or '-' for none)")
        if v == "-":
            return None
    return v


def setup_source(con, name, spec, existing):
    print(f"\n{BANNER}\n{name.upper()}  ({'required' if spec['required'] else 'optional'})\n{spec['what']}")
    choices = ["file", "sql"] + ([] if spec["required"] else ["skip"])
    default_kind = existing.get("type", "file") if existing and not existing.get("skip") else ("file" if spec["required"] else "skip")
    kind = ask_choice("Where is it? file = CSV/JSON/Parquet/XLSX path or glob; sql = a database query", choices, default_kind)
    if kind == "skip":
        return {"skip": True}
    s = {"type": kind}
    while True:
        try:
            if kind == "file":
                s["path"] = ask("  Path or glob", (existing or {}).get("path"))
            else:
                print("  Use a SQLAlchemy URL. Keep secrets out of this file: write ${MY_ENV_VAR} and set the variable.")
                s["url"] = ask("  Database URL", (existing or {}).get("url"))
                s["query"] = ask("  SELECT query", (existing or {}).get("query"))
            cols = sources.raw_relation(con, name, s, ROOT)
            n = con.execute(f"SELECT COUNT(*) FROM raw_{name}").fetchone()[0]
            print(f"  Found {n:,} rows and {len(cols)} columns: {', '.join(cols)}")
            break
        except Exception as e:  # noqa: BLE001
            print(f"  Couldn't read that: {e}")
            if ask_choice("  Try again?", ["y", "n"], "y") == "n":
                return {"skip": True} if not spec["required"] else sys.exit("A required source is missing.")
    prev = (existing or {}).get("columns") or {}
    req, opt = C.fields_for(name)
    mapping = {}
    print("  Map your columns to the standard fields:")
    for f in req + opt:
        sug = prev.get(f) if prev.get(f) in cols else C.auto_match(f, cols)
        col = pick_column(f, cols, sug, f in req)
        while col is None and f in req:
            print("      This field is required.")
            col = pick_column(f, cols, None, True)
        if col:
            mapping[f] = col
    s["columns"] = mapping
    sources.standard_view(con, name, s, ROOT)
    return s


def cmd_setup(args):
    cfg_path = Path(args.config)
    cfg = yaml.safe_load(cfg_path.read_text()) if cfg_path.exists() else yaml.safe_load((ROOT / "config.example.yaml").read_text())
    print(f"{BANNER}\nSetup writes {cfg_path}. Press Enter to keep the value in [brackets].\n{BANNER}")
    cfg["company_name"] = ask("Company name", cfg.get("company_name", "Company"))
    con = duckdb.connect()
    cfg.setdefault("sources", {})
    for name, spec in C.SOURCES.items():
        cfg["sources"][name] = setup_source(con, name, spec, cfg["sources"].get(name))
    print(f"\n{BANNER}\nOn-demand rates (rate_card), classifier settings and check tolerances are in the config file; edit them there.")
    cfg_path.write_text("# Written by `python computeclose.py setup`. Safe to edit by hand.\n"
                        "# Never put passwords or API keys here: use ${ENV_VAR}.\n" + yaml.safe_dump(cfg, sort_keys=False))
    print(f"Saved {cfg_path}. Next: python computeclose.py validate, then python computeclose.py run")


def load_cfg(path):
    p = Path(path)
    if not p.exists():
        sys.exit(f"No {p}. Run: python computeclose.py setup  (or copy config.example.yaml to config.yaml)")
    return yaml.safe_load(p.read_text())


def cmd_validate(args):
    cfg = load_cfg(args.config)
    con = duckdb.connect()
    status = sources.load_all(con, cfg, ROOT)
    for name, st in status.items():
        n = con.execute(f"SELECT COUNT(*) FROM src_{name}").fetchone()[0]
        line = f"  {name:<18} {st:<7} {n:>10,} rows"
        req, _ = C.fields_for(name)
        if n:
            nulls = [f for f in req if con.execute(f"SELECT COUNT(*) FROM src_{name} WHERE {f} IS NULL").fetchone()[0]]
            if nulls:
                line += f"   WARNING empty/unreadable values in: {', '.join(nulls)}"
        print(line)
    r = con.execute("SELECT MIN(date), MAX(date) FROM src_compute_usage").fetchone()
    print(f"Usage covers {r[0]} to {r[1]}")
    bad = con.execute(f"SELECT DISTINCT bucket FROM (SELECT bucket FROM src_run_registry UNION SELECT bucket FROM src_tag_map "
                      f"UNION SELECT bucket FROM src_budget) WHERE bucket IS NOT NULL AND bucket NOT IN ({', '.join(repr(b) for b in C.BUCKETS)})").fetchall()
    if bad:
        print(f"WARNING: unknown bucket values (rows ignored): {', '.join(b for (b,) in bad)}. Use: {', '.join(C.BUCKETS)}")
    pools = con.execute("""SELECT DISTINCT provider, gpu_type FROM src_compute_usage
                           EXCEPT SELECT provider, gpu_type FROM src_vendor_contracts""").fetchall()
    card = {(str(x['provider']).lower(), str(x['gpu_type']).lower()) for x in (cfg.get("rate_card") or [])}
    miss = [f"{p} {g}" for p, g in pools if (p, g) not in card]
    if miss:
        print(f"WARNING: no contract and no rate_card price for: {', '.join(miss)}. Add them to rate_card in the config.")
    print("Validation finished.")


def cmd_run(args):
    from lib.run import close
    close(load_cfg(args.config), ROOT, as_of=args.as_of, out_dir=args.out)


def cmd_template(args):
    from lib.workbook import build
    out = ROOT / "template" / "Compute_Close_Template.xlsx"
    build(out)
    print(f"Wrote {out}")


def cmd_example(args):
    import subprocess
    subprocess.run([sys.executable, str(ROOT / "examples" / "generate_example_data.py")], check=True)
    from lib.run import close
    cfg = load_cfg(ROOT / "examples" / "config.example-data.yaml")
    close(cfg, ROOT, as_of=args.as_of, out_dir=args.out or "examples/outputs")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["setup", "validate", "run", "template", "example"])
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--as-of", help="month to close, YYYY-MM (default: last complete month in the data)")
    ap.add_argument("--out", help="output folder")
    args = ap.parse_args()
    {"setup": cmd_setup, "validate": cmd_validate, "run": cmd_run, "template": cmd_template, "example": cmd_example}[args.command](args)


if __name__ == "__main__":
    main()
