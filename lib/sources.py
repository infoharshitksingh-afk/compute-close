"""
Load every configured source into DuckDB as a view with the standard column names and types.

Two kinds of location are supported:
  type: file  - a path or glob to CSV, JSON / JSON Lines (optionally .gz), Parquet, or an .xlsx sheet
  type: sql   - a database the team can query: a SQLAlchemy URL plus a SELECT query

Each source becomes a view named src_<source>. Fields the team didn't map come through as typed
NULL columns, so the SQL never has to care which ones exist.
"""

import os
from pathlib import Path

from . import contract as C


def _type(field):
    if field in C.NUMERIC_FIELDS:
        return "DOUBLE"
    if field in C.DATE_FIELDS or field in C.MONTH_FIELDS:
        return "DATE"
    if field in C.BOOL_FIELDS:
        return "BOOLEAN"
    return "VARCHAR"


def _q(name):
    return '"' + str(name).replace('"', '""') + '"'


def _reader(path, fmt=None):
    p = str(path).lower()
    fmt = fmt or ("parquet" if ".parquet" in p else "json" if ".json" in p else "csv")
    path_sql = "'" + str(path).replace("'", "''") + "'"
    if fmt == "parquet":
        return f"read_parquet({path_sql}, union_by_name = true)"
    if fmt == "json":
        return f"read_json_auto({path_sql}, union_by_name = true)"
    return f"read_csv_auto({path_sql}, header = true, union_by_name = true, all_varchar = true)"


def raw_relation(con, name, spec, base_dir="."):
    """Register the raw (unmapped) source as raw_<name> and return its column names."""
    kind = spec.get("type", "file")
    if kind == "file":
        path = spec["path"]
        if not os.path.isabs(path) and not path.startswith(("s3://", "gs://", "http")):
            path = str(Path(base_dir) / path)
        if path.lower().endswith((".xlsx", ".xlsm")):
            import pandas as pd
            df = pd.read_excel(path, sheet_name=spec.get("sheet", 0), dtype=str)
            con.register(f"df_{name}", df)
            con.execute(f"CREATE OR REPLACE TABLE raw_{name} AS SELECT * FROM df_{name}")
        else:
            con.execute(f"CREATE OR REPLACE VIEW raw_{name} AS SELECT * FROM {_reader(path, spec.get('format'))}")
    elif kind == "sql":
        import pandas as pd
        from sqlalchemy import create_engine, text
        url = os.path.expandvars(spec["url"])  # lets the URL read secrets from env vars, e.g. ${WAREHOUSE_URL}
        with create_engine(url).connect() as c:
            df = pd.read_sql(text(spec["query"]), c)
        con.register(f"df_{name}", df)
        con.execute(f"CREATE OR REPLACE TABLE raw_{name} AS SELECT * FROM df_{name}")
    else:
        raise ValueError(f"{name}: unknown source type '{kind}' (use 'file' or 'sql')")
    return [r[0] for r in con.execute(f"DESCRIBE raw_{name}").fetchall()]


def _cast(field, col):
    c = f"CAST({_q(col)} AS VARCHAR)"
    if field in C.MONTH_FIELDS:
        return (f"date_trunc('month', COALESCE(TRY_CAST(left(trim({c}), 10) AS DATE), "
                f"TRY_CAST(left(trim({c}), 7) || '-01' AS DATE)))::DATE")
    if field in C.DATE_FIELDS:
        return f"TRY_CAST(left(trim({c}), 10) AS DATE)"
    if field in C.NUMERIC_FIELDS:
        return f"TRY_CAST(replace(replace(trim({c}), ',', ''), '$', '') AS DOUBLE)"
    if field in C.BOOL_FIELDS:
        return f"TRY_CAST(trim({c}) AS BOOLEAN)"
    if field in C.LOWER_FIELDS:
        return f"NULLIF(lower(trim({c})), '')"
    return f"NULLIF(trim({c}), '')"


def _null(field):
    return f"CAST(NULL AS {_type(field)})"


def standard_view(con, name, spec, base_dir="."):
    """Create src_<name> with standard columns. Returns the list of unmapped required fields."""
    cols = raw_relation(con, name, spec, base_dir)
    mapping = {k: v for k, v in (spec.get("columns") or {}).items() if v}
    req, opt = C.fields_for(name)
    bad = [f"{f} -> '{c}'" for f, c in mapping.items() if c not in cols]
    if bad:
        raise ValueError(f"{name}: mapped columns not found in the data: {', '.join(bad)}. Columns available: {cols}")
    missing = [f for f in req if f not in mapping]
    if missing:
        return missing
    parts = [f"{_cast(f, mapping[f]) if f in mapping else _null(f)} AS {f}" for f in req + opt]
    con.execute(f"CREATE OR REPLACE VIEW src_{name} AS SELECT {', '.join(parts)} FROM raw_{name}")
    return []


def empty_view(con, name):
    """A typed, empty src_<name> for optional sources the team doesn't have."""
    req, opt = C.fields_for(name)
    parts = [f"{_null(f)} AS {f}" for f in req + opt]
    con.execute(f"CREATE OR REPLACE VIEW src_{name} AS SELECT {', '.join(parts)} WHERE FALSE")


def load_all(con, cfg, base_dir="."):
    """Load every source. Returns {source: 'loaded'|'empty'}."""
    status = {}
    for name, spec in C.SOURCES.items():
        s = (cfg.get("sources") or {}).get(name)
        if not s or s.get("skip"):
            if spec["required"]:
                raise ValueError(f"Required source '{name}' is not configured. Run: python computeclose.py setup")
            empty_view(con, name)
            status[name] = "empty"
            continue
        missing = standard_view(con, name, s, base_dir)
        if missing:
            raise ValueError(f"{name}: required fields not mapped: {', '.join(missing)}. Run: python computeclose.py setup")
        status[name] = "loaded"
    con.execute("CREATE OR REPLACE TABLE source_status AS SELECT * FROM (VALUES "
                + ", ".join(f"('{k}', {str(v == 'loaded').upper()})" for k, v in status.items())
                + ") t(source, loaded)")
    return status
