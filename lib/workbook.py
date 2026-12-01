"""
Build the formula-only workbook template.

Rule: numbers enter ONLY through the Data_ sheets (written by the runner, or pasted by hand).
Every cell on a report tab is a formula, a label, or a yellow input. Report tabs read a 12-month
window that ends at the as-of month in Data_Params, so the same template works for any month.

    python computeclose.py template      # rebuilds template/Compute_Close_Template.xlsx
"""

import json

from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as CL
from openpyxl.worksheet.datavalidation import DataValidation

from . import contract as C
from .schema import (DATA_SHEETS, MAX_CHECKS, MAX_CLASS, MAX_CONTRACTS, MAX_CUSTOMERS, MAX_POOLS, MAX_PROVIDERS,
                     MAX_RUNS, MAX_TEAMS, MAX_MODELS, PARAMS, P, WINDOW)

F = "Arial"
BLUE = Font(name=F, size=10, color="0000FF")
BLACK = Font(name=F, size=10, color="000000")
BOLD = Font(name=F, size=10, bold=True)
TITLE = Font(name=F, size=14, bold=True, color="1F3A5F")
SUB = Font(name=F, size=9, italic=True, color="555555")
NOTE = Font(name=F, size=9, color="7F7F7F")
HDR = Font(name=F, size=10, bold=True, color="FFFFFF")
RED_B = Font(name=F, size=11, bold=True, color="C00000")
BIG = Font(name=F, size=16, bold=True, color="1F3A5F")
HFILL = PatternFill("solid", fgColor="1F3A5F")
DFILL = PatternFill("solid", fgColor="5B6770")
SEC = PatternFill("solid", fgColor="E8EEF5")
TOT = PatternFill("solid", fgColor="F2F2F2")
YEL = PatternFill("solid", fgColor="FFF2CC")
WRAP = Alignment(wrap_text=True, vertical="top")
TOPB = Border(top=Side(style="thin", color="7F7F7F"))

NUM = '#,##0;(#,##0);"-"'
NUM1 = '#,##0.0;(#,##0.0);"-"'
USD = '$#,##0;($#,##0);"-"'
USD2 = '$#,##0.00;($#,##0.00);"-"'
USDK = '$#,##0,"k";($#,##0,"k");"-"'
PCT = '0.0%;(0.0%);"-"'
PCT0 = '0%;(0%);"-"'
DATEF = 'yyyy-mm-dd'
MONF = 'mmm yy'

ASOF = P("as_of_month")
WSTART = P("window_start")
EOM = f"EOMONTH({ASOF},0)"
INPUT_CELLS = {}
BUCKET_ROWS = len(C.BUCKETS)          # Data_Buckets rows 2..(1+n)
BK = f"Data_Buckets!$A$2:$A${1 + BUCKET_ROWS}"
BT = f"Data_Buckets!$C$2:$C${1 + BUCKET_ROWS}"


# ------------------------------------------------------------------ helpers
def put(ws, ref, v, font=BLACK, fmt=None, fill=None, wrap=False, bold=False):
    c = ws[ref]
    c.value = v
    c.font = BOLD if bold else font
    if fmt:
        c.number_format = fmt
    if fill:
        c.fill = fill
    if wrap:
        c.alignment = WRAP
    return c


def header(ws, row, labels, col=1, fill=HFILL):
    for j, lab in enumerate(labels):
        c = ws.cell(row=row, column=col + j, value=lab)
        c.font = HDR
        c.fill = fill
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center" if j else "left")


def title(ws, text, sub):
    put(ws, "A1", text, TITLE)
    put(ws, "A2", f'="As of "&TEXT({ASOF},"mmmm yyyy")&IF({P("data_note")}<>"",".  "&{P("data_note")},"")', SUB)
    put(ws, "A3", sub, SUB)
    ws.sheet_view.showGridLines = False


def section(ws, row, text, ncols):
    for j in range(1, ncols + 1):
        ws.cell(row=row, column=j).fill = SEC
    put(ws, f"A{row}", text, BOLD, fill=SEC)


def widths(ws, spec):
    for col, w in spec.items():
        ws.column_dimensions[col].width = w


def ix(sheet, col, n):
    ref = f"INDEX({sheet}!${col}:${col},{n}+1)"
    return f'IF({ref}="","",{ref})'


def rng(sheet, col):
    return f"{sheet}!${col}:${col}"


AL = lambda c: rng("Data_Alloc", c)          # noqa: E731  A month B provider C gpu D bucket E customer F team G method H hours I cost
PO = lambda c: rng("Data_Pools", c)          # noqa: E731  A month B prov C gpu D res_h E used_h F over_h G idle_h H res$ I over$ J idle$ K exp$ L bill_h M inv_h N inv$
RV = lambda c: rng("Data_Revenue", c)        # noqa: E731
BU = lambda c: rng("Data_Budget", c)         # noqa: E731
OC = lambda c: rng("Data_OtherCharges", c)   # noqa: E731
KC = lambda c: f"Data_Contracts!${c}$2:${c}$500"  # noqa: E731


def month_cols(ws, row, col0=3, n=WINDOW, label="12 months"):
    for j in range(n):
        put(ws, f"{CL(col0 + j)}{row}", f"=EDATE({WSTART},{j})", HDR, MONF, HFILL)
        ws[f"{CL(col0 + j)}{row}"].alignment = Alignment(horizontal="center")
    if label:
        put(ws, f"{CL(col0 + n)}{row}", label, HDR, None, HFILL)


def sumifs(rng_sum, *pairs):
    return "SUMIFS(" + ",".join([rng_sum] + [str(x) for x in pairs]) + ")"


def status_colors(ws, ref, col_letter, first_row):
    red = PatternFill("solid", fgColor="F4CCCC")
    amb = PatternFill("solid", fgColor="FCE5CD")
    grn = PatternFill("solid", fgColor="D9EAD3")
    gry = PatternFill("solid", fgColor="EEEEEE")
    for word, fill in (("FLAG", red), ("INFO", amb), ("PASS", grn), ("SKIP", gry)):
        ws.conditional_formatting.add(ref, FormulaRule(formula=[f'${col_letter}{first_row}="{word}"'], fill=fill))


# ------------------------------------------------------------------ build
def build(path):
    INPUT_CELLS.clear()
    wb = Workbook()
    order = ["Start", "Summary", "Checks", "Spend", "Allocation", "Customers", "Models", "Utilization", "Commitments",
             "Forecast", "Runs", "Classification", "Overrides"]
    sh = {}
    sh[order[0]] = wb.active
    sh[order[0]].title = order[0]
    for name in order[1:]:
        sh[name] = wb.create_sheet(name)
    for name, cols in DATA_SHEETS.items():
        ws = wb.create_sheet(name)
        header(ws, 1, cols, fill=DFILL)
        ws.sheet_properties.tabColor = "8A939B"
        ws.freeze_panes = "A2"
        for j, c in enumerate(cols):
            ws.column_dimensions[CL(1 + j)].width = max(12, len(c) + 4)
    dp = wb["Data_Params"]
    for i, (k, d) in enumerate(PARAMS):
        put(dp, f"A{i + 2}", k)
        put(dp, f"C{i + 2}", d, SUB)
    for k in ("as_of_month", "window_start", "data_first_date", "data_last_date"):
        dp[P(k).split("!")[1].replace("$", "")].number_format = DATEF
    widths(dp, {"A": 24, "B": 26, "C": 60})
    db = wb["Data_Buckets"]
    for i, (b, (lab, tr, desc)) in enumerate(C.BUCKETS.items(), start=2):
        for j, v in enumerate((b, lab, tr, desc), start=1):
            db.cell(row=i, column=j, value=v)
    widths(db, {"A": 26, "B": 26, "C": 12, "D": 90})

    ov = build_overrides(sh["Overrides"])
    build_start(sh["Start"])
    fref = build_forecast(sh["Forecast"], ov)
    build_summary(sh["Summary"], ov, fref)
    build_checks(sh["Checks"])
    build_spend(sh["Spend"])
    build_allocation(sh["Allocation"])
    build_customers(sh["Customers"], ov)
    build_models(sh["Models"])
    build_utilization(sh["Utilization"])
    build_commitments(sh["Commitments"])
    build_runs(sh["Runs"], ov)
    build_classification(sh["Classification"])

    colors = {"Start": "1F3A5F", "Summary": "1F3A5F", "Checks": "C00000", "Overrides": "E69138", "Customers": "38761D", "Models": "38761D",
              "Classification": "674EA7"}
    for n, ws in sh.items():
        ws.sheet_properties.tabColor = colors.get(n, "3C78D8")
    wb.calculation.fullCalcOnLoad = True
    wb.save(path)
    path.with_name("input_cells.json").write_text(json.dumps(INPUT_CELLS, indent=1))


# ------------------------------------------------------------------ Overrides
OV_SWITCH = "Overrides!$C$4"
OV_IN0 = 8


def build_overrides(OV):
    title(OV, "Overrides: change a judgment input without touching the data",
          "Type in the yellow cells only. A blank, a word, an error or a value outside the allowed range is ignored and the model value is used.")
    put(OV, "A4", "Master switch", BOLD)
    put(OV, "C4", "ON", RED_B, None, YEL)
    put(OV, "D4", "ON = use the overrides below. OFF = every tab uses the model values; nothing typed here is lost.", SUB)
    sw = DataValidation(type="list", formula1='"ON,OFF"', allow_blank=False, showErrorMessage=True)
    OV.add_data_validation(sw)
    sw.add("C4")
    put(OV, "A5", "Active now", BOLD)
    header(OV, OV_IN0 - 1, ["Key", "Input", "Model value", "Override", "Used", "Status", "Allowed range", "Why / who / date"])
    rows = {}

    def ovr(key, label, default, fmt, lo, hi, seed=None):
        rr = OV_IN0 + len(rows)
        rows[key] = rr
        put(OV, f"A{rr}", key, SUB)
        put(OV, f"B{rr}", label, wrap=True)
        put(OV, f"C{rr}", default, BLUE if seed else BLACK, fmt)
        put(OV, f"D{rr}", None, BLUE, fmt, YEL)
        D = f"D{rr}"
        ok = f'AND({OV_SWITCH}="ON",ISNUMBER({D}),{D}>={lo},{D}<={hi})'
        put(OV, f"E{rr}", f"=IFERROR(IF({ok},{D},C{rr}),C{rr})", BOLD, fmt)
        put(OV, f"F{rr}", f'=IFERROR(IF(ISBLANK({D}),"",IF({OV_SWITCH}<>"ON","Switch OFF",IF(NOT(ISNUMBER({D})),"Ignored: not a number",'
                          f'IF(OR({D}<{lo},{D}>{hi}),"Ignored: outside range","Applied")))),"Ignored: error value")')
        put(OV, f"G{rr}", f"{lo:,.4g} to {hi:,.4g}", SUB)
        OV[f"H{rr}"].fill = YEL
        dv = DataValidation(type="decimal", operator="between", formula1=str(lo), formula2=str(hi), allow_blank=True,
                            showErrorMessage=True, errorTitle="Outside the allowed range",
                            error=f"Enter a number from {lo:g} to {hi:g}, or leave blank to use the model value.")
        OV.add_data_validation(dv)
        dv.add(D)
        if seed:
            INPUT_CELLS[seed] = ("Overrides", f"C{rr}")
        return f"Overrides!$E${rr}"

    ov = {
        "g_low": ovr("growth.low", "Monthly growth in GPU-hours demand: low case", 0.0, PCT, -0.5, 1, "forecast.growth.low"),
        "g_base": ovr("growth.base", "Monthly growth in GPU-hours demand: base case", 0.04, PCT, -0.5, 1, "forecast.growth.base"),
        "g_high": ovr("growth.high", "Monthly growth in GPU-hours demand: high case", 0.08, PCT, -0.5, 1, "forecast.growth.high"),
        "rev_g": ovr("revenue_growth", "Monthly revenue growth (runway)", 0.03, PCT, -0.5, 1, "forecast.revenue_growth"),
        "over_rate": ovr("overflow_rate", "$ per GPU-hour for demand above reserved capacity (model: this month's overage + on-demand average)",
                         f"=IFERROR({sumifs(PO('I'), PO('A'), ASOF)}/{sumifs(PO('F'), PO('A'), ASOF)},3.49)", USD2, 0, 100),
        "renew": ovr("renew_expiring", "Renew contracts that end inside the forecast at the same terms? 1 = yes, 0 = no", 1, "0", 0, 1,
                     "forecast.renew_expiring"),
        "cash": ovr("cash_balance_usd", "Cash at the end of the as-of month, $", 0, USD, 0, 1e11, "forecast.cash_balance_usd"),
        "burn": ovr("non_compute_burn_usd", "Monthly spend other than compute (payroll, office, tools), $", 0, USD, 0, 1e10,
                    "forecast.non_compute_burn_usd"),
        "oh_pct": ovr("overhead_to_customers_pct", "Customers tab: share of idle + platform cost loaded onto customers (1 = their full usage share)",
                      1.0, PCT0, 0, 1, "forecast.overhead_to_customers_pct"),
        "run_over": ovr("run_overrun_pct", "Runs tab: flag a run once actual GPU-hours exceed plan by more than", 0.2, PCT0, 0, 5,
                        "checks.run_overrun_pct"),
    }
    last = OV_IN0 + len(rows) - 1
    put(OV, "C5", f'=IF({OV_SWITCH}<>"ON","Switch is OFF: model values everywhere",COUNTIF($F${OV_IN0}:$F${last},"Applied")&" override(s) applied")', BOLD)
    widths(OV, {"A": 24, "B": 62, "C": 14, "D": 14, "E": 14, "F": 22, "G": 16, "H": 34})
    for r in range(OV_IN0, last + 1):
        OV.row_dimensions[r].height = 28
    OV.freeze_panes = f"A{OV_IN0}"
    return ov


# ------------------------------------------------------------------ Start
def build_start(ws):
    put(ws, "A1", "=Data_Params!$B$4&\": monthly compute close\"", TITLE)
    put(ws, "A2", f'="As of "&TEXT({ASOF},"mmmm yyyy")&IF({P("data_note")}<>"",".  "&{P("data_note")},"")', RED_B)
    ws.sheet_view.showGridLines = False
    lines = [
        ("What this is", None),
        ("GPU spend for the month, reconciled to provider invoices and contracts, split into buckets (customer post-training, inference, evals, "
         "research, platform, idle). Usage is priced at the public price list to check booked revenue, and margin is shown per customer and per model. Every number on a report tab is a formula that reads the grey Data_ tabs.", 1),
        ("How jobs get a bucket", None),
        ("1) run_id in the run registry  2) a tag_map rule  3) Jev answers two choice questions (bucket, customer) and is accepted at or above the "
         "threshold  4) only what Jev is unsure about goes to an LLM  5) anything left is Unallocated and listed on the Classification tab.", 1),
        ("Put your own data in (two ways)", None),
        ("A. Run it:  python computeclose.py setup  (points at your files / warehouse and maps columns), then  python computeclose.py run.  "
         "The runner fills every Data_ tab.", 1),
        ("B. Paste it:  paste exports into the Data_ tabs below, keeping the column order in row 1. Months must be real dates on the 1st "
         "(2026-11-01). Set Data_Params!B2 to the month you are closing. The panel on the right tells you if anything won't add up.", 1),
    ]
    r = 4
    for text, body in lines:
        if body:
            put(ws, f"A{r}", text, BLACK, wrap=True)
            ws.merge_cells(f"A{r}:E{r}")
            ws.row_dimensions[r].height = 54
        else:
            put(ws, f"A{r}", text, BOLD)
        r += 1
    r += 1
    section(ws, r, "Data_ tabs: what goes where", 5)
    r += 1
    header(ws, r, ["Tab", "One row per", "Paste from", "Needed for"])
    tabs = [
        ("Data_Alloc", "month x provider x GPU x bucket x customer x team x model", "runner, or your own cost allocation", "Everything"),
        ("Data_Pools", "month x provider x GPU type", "runner (reserved / used / invoiced)", "Spend, Utilization, Checks"),
        ("Data_Contracts", "compute contract", "your contract tracker", "Commitments, Forecast"),
        ("Data_Revenue", "month x customer", "accounting (recognised revenue)", "Customers (margin)"),
        ("Data_Billing", "month x customer x model x product", "usage / metering + price list", "Customers, Models"),
        ("Data_ApiCost", "month x customer x model", "third-party model invoices", "Customers, Models"),
        ("Data_Prices", "model", "docs.trajectory.ai/pricing", "Models"),
        ("Data_Customers", "customer", "CRM / billing customer list", "Customers"),
        ("Data_Budget", "month x bucket", "the compute budget", "Allocation, Forecast"),
        ("Data_Runs", "run", "run registry + runner", "Runs"),
        ("Data_Class", "distinct job tag set", "runner (classifier output)", "Classification"),
        ("Data_Checks", "check result", "runner", "Checks, Summary"),
    ]
    for t in tabs:
        r += 1
        for j, v in enumerate(t):
            put(ws, f"{CL(1 + j)}{r}", v, BLACK, wrap=True)
    # health panel
    put(ws, "G4", "Data health (works on pasted data too)", BOLD)
    header(ws, 5, ["Check", "Value", "Status"], col=7)
    n = "100000"
    health = [
        ("As-of month (Data_Params!B2)", f"={ASOF}", DATEF, f'=IF(ISNUMBER({ASOF}),"OK","Fix: enter a date")'),
        ("Rows in Data_Alloc", "=MAX(0,COUNTA(Data_Alloc!$A:$A)-1)", NUM, '=IF(H7>0,"OK","Fix: no cost rows")'),
        ("Data_Alloc rows in the as-of month", f"=COUNTIFS({AL('A')},{ASOF})", NUM, '=IF(H8>0,"OK","Fix: no rows for this month")'),
        ("Months typed as text (Alloc, Pools, Revenue, Budget)",
         f"=(COUNTA(Data_Alloc!$A$2:$A${n})-COUNT(Data_Alloc!$A$2:$A${n}))+(COUNTA(Data_Pools!$A$2:$A${n})-COUNT(Data_Pools!$A$2:$A${n}))"
         f"+(COUNTA(Data_Revenue!$A$2:$A${n})-COUNT(Data_Revenue!$A$2:$A${n}))+(COUNTA(Data_Budget!$A$2:$A${n})-COUNT(Data_Budget!$A$2:$A${n}))",
         NUM, '=IF(H9=0,"OK","Fix: retype as dates")'),
        ("Data_Alloc rows with a bucket not on Data_Buckets",
         f"=SUMPRODUCT((Data_Alloc!$D$2:$D${n}<>\"\")*(COUNTIF({BK},Data_Alloc!$D$2:$D${n})=0))", NUM, '=IF(H10=0,"OK","Fix: use bucket keys")'),
        ("Revenue rows whose customer isn't on Data_Customers",
         f"=SUMPRODUCT((Data_Revenue!$B$2:$B${n}<>\"\")*(COUNTIF(Data_Customers!$A$2:$A$1000,Data_Revenue!$B$2:$B${n})=0))", NUM,
         '=IF(H11=0,"OK","Fix: add them to Data_Customers")'),
        ("Cost rows whose customer isn't on Data_Customers",
         f"=SUMPRODUCT((Data_Alloc!$E$2:$E${n}<>\"\")*(COUNTIF(Data_Customers!$A$2:$A$1000,Data_Alloc!$E$2:$E${n})=0))", NUM,
         '=IF(H12=0,"OK","Fix: add them to Data_Customers")'),
        ("Customers on the list (Customers tab shows the first 25)", "=MAX(0,COUNTA(Data_Customers!$A:$A)-1)", NUM,
         f'=IF(H13<={MAX_CUSTOMERS},"OK","Note: only the first {MAX_CUSTOMERS} show")'),
        ("Billing rows whose model isn't on Data_Prices",
         f"=SUMPRODUCT((Data_Billing!$C$2:$C${n}<>\"\")*(COUNTIF(Data_Prices!$A$2:$A$500,Data_Billing!$C$2:$C${n})=0))", NUM,
         '=IF(H14=0,"OK","Fix: add the model to Data_Prices")'),
        ("Data_Alloc vs Data_Pools expected cost, as-of month ($ difference)",
         f"={sumifs(AL('I'), AL('A'), ASOF)}-{sumifs(PO('K'), PO('A'), ASOF)}", USD,
         f'=IF(COUNTIFS({PO("A")},{ASOF})=0,"Note: Data_Pools empty",IF(ABS(H15)<1,"OK","Check: allocation doesn\'t tie to pools"))'),
    ]
    for i, (lab, f, fmt, st) in enumerate(health, start=6):
        put(ws, f"G{i}", lab, wrap=True)
        put(ws, f"H{i}", f, BOLD, fmt)
        put(ws, f"I{i}", st, BOLD)
        ws.row_dimensions[i].height = 26
    ws.conditional_formatting.add("I6:I15", FormulaRule(formula=['LEFT(I6,3)="Fix"'], fill=PatternFill("solid", fgColor="F4CCCC")))
    ws.conditional_formatting.add("I6:I15", FormulaRule(formula=['I6="OK"'], fill=PatternFill("solid", fgColor="D9EAD3")))
    widths(ws, {"A": 18, "B": 34, "C": 30, "D": 22, "E": 6, "F": 3, "G": 44, "H": 14, "I": 32})


# ------------------------------------------------------------------ Summary
def build_summary(ws, ov, fref):
    title(ws, "Summary", "Expected cost = reserved hours at contract rates + usage above them at overage / on-demand rates. Invoices are checked against it.")
    put(ws, "A1", "=Data_Params!$B$4&\": compute close summary\"", TITLE)
    header(ws, 5, ["", "This month", "Last month", "Change", "Note"])
    ws["B5"].value = f'=TEXT({ASOF},"mmm yyyy")'
    ws["C5"].value = f'=TEXT(EDATE({ASOF},-1),"mmm yyyy")'
    prev = f"EDATE({ASOF},-1)"

    def both(expr):
        return expr.replace("@M", ASOF), expr.replace("@M", prev)

    cogs = f'SUMPRODUCT(SUMIFS({AL("I")},{AL("A")},@M,{AL("D")},{BK})*({BT}="COGS"))'
    rnd = f'SUMPRODUCT(SUMIFS({AL("I")},{AL("A")},@M,{AL("D")},{BK})*({BT}="R&D"))'
    total = sumifs(AL("I"), AL("A"), "@M")
    rows = [
        ("Expected GPU cost", total, USD, "pct", "Reserved + overage + on-demand, from contracts and usage"),
        ("Invoiced GPU charges", sumifs(PO("N"), PO("A"), "@M"), USD, "pct", "Sum of GPU invoice lines"),
        ("Invoice minus expected", f'{sumifs(PO("N"), PO("A"), "@M")}-{total}', USD, "abs", "Should be ~0; see Checks"),
        ("Non-GPU invoice charges", sumifs(OC("D"), OC("A"), "@M"), USD, "pct", "Storage, network, support"),
        ("GPU-hours used", sumifs(PO("E"), PO("A"), "@M"), NUM, "pct", ""),
        ("Reserved capacity used", f'IFERROR(1-{sumifs(PO("G"), PO("A"), "@M")}/{sumifs(PO("D"), PO("A"), "@M")},"")', PCT, "pp", "Pools with a reservation"),
        ("Idle reserved cost", sumifs(AL("I"), AL("A"), "@M", AL("D"), '"idle_reserved"'), USD, "pct", "Paid for, not used"),
        ("Compute in cost of revenue (COGS)", cogs, USD, "pct", "Customer post-training, inference, evals"),
        ("Compute in R&D", rnd, USD, "pct", "Research, platform" + ", idle"),
        ("Unallocated share of spend", f'IFERROR({sumifs(AL("I"), AL("A"), "@M", AL("D"), chr(34) + "unallocated" + chr(34))}/({total}-{sumifs(AL("I"), AL("A"), "@M", AL("D"), chr(34) + "idle_reserved" + chr(34))}),0)', PCT, "pp", "Fix on the Classification tab"),
        ("Customer revenue (booked)", sumifs(RV("C"), RV("A"), "@M"), USD, "pct", "Data_Revenue"),
        ("Usage-billed revenue", sumifs(rng("Data_Billing", "O"), rng("Data_Billing", "A"), "@M"), USD, "pct",
         "Tokens x list price less discount; see Customers and Check 14"),
        ("Third-party model cost (resold tokens)", sumifs(rng("Data_ApiCost", "D"), rng("Data_ApiCost", "A"), "@M"), USD, "pct",
         "Vendor cost of evaluation / grader models"),
        ("Gross margin", f'IFERROR(1-({cogs}+{sumifs(rng("Data_ApiCost", "D"), rng("Data_ApiCost", "A"), "@M")})/{sumifs(RV("C"), RV("A"), "@M")},"")',
         PCT, "pp", "Booked revenue less customer GPU and third-party cost, before overhead"),
        ("Compute budget", sumifs(BU("C"), BU("A"), "@M"), USD, "pct", "Data_Budget"),
        ("Spend vs budget", f'IFERROR({total}/{sumifs(BU("C"), BU("A"), "@M")}-1,"")', PCT, "pp", "Positive = over budget"),
    ]
    for i, (lab, expr, fmt, chg, note) in enumerate(rows, start=6):
        a, b = both(expr)
        put(ws, f"A{i}", lab, BOLD if i in (6, 7) else BLACK)
        put(ws, f"B{i}", f"={a}", BOLD, fmt)
        put(ws, f"C{i}", f"={b}", BLACK, fmt)
        if chg == "pct":
            put(ws, f"D{i}", f'=IFERROR(B{i}/C{i}-1,"")', BLACK, PCT)
        elif chg == "pp":
            put(ws, f"D{i}", f'=IFERROR(B{i}-C{i},"")', BLACK, '+0.0" pp";-0.0" pp";"-"')
            ws[f"D{i}"].number_format = '+0.0%;-0.0%;"-"'
        else:
            put(ws, f"D{i}", f'=IFERROR(B{i}-C{i},"")', BLACK, USD)
        put(ws, f"E{i}", note, NOTE)
    r = 6 + len(rows) + 1
    section(ws, r, "Close status", 5)
    put(ws, f"A{r + 1}", "Checks", BOLD)
    put(ws, f"B{r + 1}", '=IF(COUNTIF(Data_Checks!$G:$G,"FLAG")>0,"OPEN: "&COUNTIF(Data_Checks!$G:$G,"FLAG")&" flags","CLEAN")', RED_B)
    put(ws, f"C{r + 1}", '=COUNTIF(Data_Checks!$G:$G,"INFO")&" info, "&COUNTIF(Data_Checks!$G:$G,"PASS")&" pass, "&COUNTIF(Data_Checks!$G:$G,"SKIP")&" skipped"')
    put(ws, f"A{r + 2}", "Overrides", BOLD)
    put(ws, f"B{r + 2}", "=Overrides!$C$5")
    header(ws, r + 4, ["Flag", "Scope", "$ impact", "Detail", ""])
    for k in range(1, 9):
        rr = r + 4 + k
        g = f"INDEX(Data_Checks!$G:$G,{k}+1)"
        put(ws, f"A{rr}", f'=IF({g}="FLAG",INDEX(Data_Checks!$B:$B,{k}+1),"")', wrap=True)
        put(ws, f"B{rr}", f'=IF({g}="FLAG",INDEX(Data_Checks!$C:$C,{k}+1),"")')
        put(ws, f"C{rr}", f'=IF({g}="FLAG",INDEX(Data_Checks!$F:$F,{k}+1),"")', BLACK, USD)
        put(ws, f"D{rr}", f'=IF({g}="FLAG",INDEX(Data_Checks!$H:$H,{k}+1),"")', NOTE, wrap=True)
        ws.merge_cells(f"D{rr}:E{rr}")
        ws.row_dimensions[rr].height = 26
    r = r + 14
    section(ws, r, "How the month's spend was classified", 5)
    header(ws, r + 1, ["Method", "Cost", "Share", "", ""])
    for k, (m, lab) in enumerate([("registry", "Run registry"), ("rule", "tag_map rule"), ("jev", "Jev"), ("llm", "LLM fallback"),
                                  ("unallocated", "Unallocated"), ("derived", "Idle (derived from contracts)")]):
        rr = r + 2 + k
        put(ws, f"A{rr}", lab)
        put(ws, f"B{rr}", f'={sumifs(AL("I"), AL("A"), ASOF, AL("G"), chr(34) + m + chr(34))}', BLACK, USD)
        put(ws, f"C{rr}", f'=IFERROR(B{rr}/$B$6,0)', BLACK, PCT)
    put(ws, f"D{r + 2}", f'="Jev mode: "&{P("jev_mode")}&";  LLM mode: "&{P("llm_mode")}&";  threshold "&TEXT({P("classifier_threshold")},"0%")', NOTE)
    put(ws, f"D{r + 3}", f'="Classifying this close cost "&TEXT({P("classifier_cost_usd")},"$#,##0.00")', NOTE)
    r = r + 9
    section(ws, r, "Forecast and runway (base case, from the Forecast tab)", 5)
    put(ws, f"A{r + 1}", "Compute next month")
    put(ws, f"B{r + 1}", f"={fref['next']}", BOLD, USD)
    put(ws, f"A{r + 2}", "Runway, months")
    put(ws, f"B{r + 2}", f"={fref['runway']}", BOLD, '0.0')
    put(ws, f"C{r + 2}", f'=IF({ov["cash"]}=0,"Enter cash on the Overrides tab","")', NOTE)
    widths(ws, {"A": 36, "B": 18, "C": 18, "D": 16, "E": 46})
    ws.freeze_panes = "A6"


# ------------------------------------------------------------------ Checks
def build_checks(ws):
    title(ws, "Checks", "Fixed rules written by the runner. FLAG = a person must look. Explain a flag in the yellow columns; never change the rule to make it pass.")
    header(ws, 5, ["No.", "Check", "Scope", "Expected", "Actual", "$ impact", "Status", "Detail", "Explanation", "Owner"])
    for k in range(1, MAX_CHECKS + 1):
        r = 5 + k
        for col, src, fmt in (("A", "A", "0"), ("B", "B", None), ("C", "C", None), ("D", "D", '#,##0.####;(#,##0.####);"-"'),
                              ("E", "E", '#,##0.####;(#,##0.####);"-"'), ("F", "F", USD), ("G", "G", None), ("H", "H", None)):
            put(ws, f"{col}{r}", f"={ix('Data_Checks', src, k)}", BLACK, fmt)
        ws[f"I{r}"].fill = YEL
        ws[f"J{r}"].fill = YEL
    status_colors(ws, f"A6:H{5 + MAX_CHECKS}", "G", 6)
    widths(ws, {"A": 5, "B": 40, "C": 30, "D": 13, "E": 13, "F": 12, "G": 8, "H": 70, "I": 36, "J": 14})
    ws.freeze_panes = "C6"
    ws.auto_filter.ref = f"A5:J{5 + MAX_CHECKS}"


# ------------------------------------------------------------------ Spend
def build_spend(ws):
    title(ws, "Spend", "Expected GPU cost by provider and pool, and how it ties to what was invoiced. $ per month.")
    month_cols(ws, 5)
    M = lambda j: f"{CL(3 + j)}$5"  # noqa: E731
    r = 6
    section(ws, r, "By provider", 15)
    first = r + 1
    for n in range(1, MAX_PROVIDERS + 1):
        rr = r + n
        put(ws, f"B{rr}", f"={ix('Data_Lists', 'B', n)}")
        for j in range(WINDOW):
            put(ws, f"{CL(3 + j)}{rr}", f'=IF($B{rr}="","",{sumifs(AL("I"), AL("A"), M(j), AL("B"), f"$B{rr}")})', BLACK, USD)
        put(ws, f"O{rr}", f'=IF($B{rr}="","",SUM(C{rr}:N{rr}))', BOLD, USD)
    last = r + MAX_PROVIDERS
    tr = last + 1
    put(ws, f"B{tr}", "Expected GPU cost", BOLD)
    for j in range(WINDOW + 1):
        c = CL(3 + j)
        put(ws, f"{c}{tr}", f"=SUM({c}{first}:{c}{last})", BOLD, USD, TOT)
    r = tr + 2
    section(ws, r, "By pool (provider and GPU type)", 15)
    for n in range(1, MAX_POOLS + 1):
        rr = r + n
        put(ws, f"A{rr}", f"={ix('Data_Lists', 'C', n)}")
        put(ws, f"B{rr}", f"={ix('Data_Lists', 'D', n)}")
        for j in range(WINDOW):
            put(ws, f"{CL(3 + j)}{rr}", f'=IF($A{rr}="","",{sumifs(PO("K"), PO("A"), M(j), PO("B"), f"$A{rr}", PO("C"), f"$B{rr}")})', BLACK, USD)
        put(ws, f"O{rr}", f'=IF($A{rr}="","",SUM(C{rr}:N{rr}))', BOLD, USD)
    r = r + MAX_POOLS + 2
    section(ws, r, "Invoices vs expected", 15)
    lines = [
        ("Expected GPU cost", lambda j: f"={CL(3 + j)}{tr}", USD),
        ("Invoiced GPU charges", lambda j: f'={sumifs(PO("N"), PO("A"), M(j))}', USD),
        ("Invoiced minus expected", lambda j: f"={CL(3 + j)}{r + 2}-{CL(3 + j)}{r + 1}", USD),
        ("Difference, %", lambda j: f'=IFERROR({CL(3 + j)}{r + 3}/{CL(3 + j)}{r + 1},"")', PCT),
        ("Non-GPU charges (storage, network)", lambda j: f'={sumifs(OC("D"), OC("A"), M(j))}', USD),
        ("Total invoiced", lambda j: f"={CL(3 + j)}{r + 2}+{CL(3 + j)}{r + 5}", USD),
    ]
    for k, (lab, f, fmt) in enumerate(lines, start=1):
        put(ws, f"B{r + k}", lab, BOLD if k in (3, 6) else BLACK)
        for j in range(WINDOW):
            put(ws, f"{CL(3 + j)}{r + k}", f(j), BLACK, fmt)
        if fmt == USD:
            put(ws, f"O{r + k}", f"=SUM(C{r + k}:N{r + k})", BOLD, USD)
    ws.conditional_formatting.add(f"C{r + 3}:N{r + 3}", CellIsRule(operator="notBetween", formula=["-1", "1"],
                                                                 fill=PatternFill("solid", fgColor="F4CCCC")))
    r = r + 8
    section(ws, r, "GPU-hours", 15)
    for k, (lab, col) in enumerate([("Used", "E"), ("Reserved", "D"), ("Above reservation (overage + on-demand)", "F"),
                                    ("Reserved but idle", "G")], start=1):
        put(ws, f"B{r + k}", lab)
        for j in range(WINDOW):
            put(ws, f"{CL(3 + j)}{r + k}", f'={sumifs(PO(col), PO("A"), M(j))}', BLACK, NUM)
        put(ws, f"O{r + k}", f"=SUM(C{r + k}:N{r + k})", BOLD, NUM)
    widths(ws, {"A": 12, "B": 34, **{CL(3 + j): 11.5 for j in range(WINDOW)}, "O": 13})
    ws.freeze_panes = "C6"


# ------------------------------------------------------------------ Allocation
def build_allocation(ws):
    title(ws, "Allocation", "Where the money went: every dollar of expected GPU cost in a bucket, and by team. Treatment decides COGS vs R&D.")
    month_cols(ws, 5)
    put(ws, "P5", "Share", HDR, None, HFILL)
    put(ws, "A5", "Treatment", HDR, None, HFILL)
    M = lambda j: f"{CL(3 + j)}$5"  # noqa: E731
    r = 6
    section(ws, r, "By bucket", 16)
    first = r + 1
    for n in range(1, BUCKET_ROWS + 1):
        rr = r + n
        put(ws, f"A{rr}", f"={ix('Data_Buckets', 'C', n)}", NOTE)
        put(ws, f"B{rr}", f"={ix('Data_Buckets', 'B', n)}")
        key = f"INDEX(Data_Buckets!$A:$A,{n}+1)"
        for j in range(WINDOW):
            put(ws, f"{CL(3 + j)}{rr}", f'={sumifs(AL("I"), AL("A"), M(j), AL("D"), key)}', BLACK, USD)
        put(ws, f"O{rr}", f"=SUM(C{rr}:N{rr})", BOLD, USD)
    last = r + BUCKET_ROWS
    tr = last + 1
    put(ws, f"B{tr}", "Total", BOLD)
    for j in range(WINDOW + 1):
        put(ws, f"{CL(3 + j)}{tr}", f"=SUM({CL(3 + j)}{first}:{CL(3 + j)}{last})", BOLD, USD, TOT)
    for rr in range(first, tr + 1):
        put(ws, f"P{rr}", f"=IFERROR(O{rr}/$O${tr},0)", BLACK, PCT)
    for k, t in enumerate(["COGS", "R&D", "Unassigned"], start=1):
        rr = tr + k
        put(ws, f"B{rr}", f"  of which {t}", NOTE)
        for j in range(WINDOW + 1):
            c = CL(3 + j)
            put(ws, f"{c}{rr}", f'=SUMIF($A${first}:$A${last},"{t}",{c}${first}:{c}${last})', NOTE, USD)
        put(ws, f"P{rr}", f"=IFERROR(O{rr}/$O${tr},0)", NOTE, PCT)
    r = tr + 5
    section(ws, r, "By team", 16)
    first = r + 1
    for n in range(1, MAX_TEAMS + 1):
        rr = r + n
        put(ws, f"B{rr}", f"={ix('Data_Lists', 'E', n)}")
        for j in range(WINDOW):
            put(ws, f"{CL(3 + j)}{rr}", f'=IF($B{rr}="","",{sumifs(AL("I"), AL("A"), M(j), AL("F"), f"$B{rr}")})', BLACK, USD)
        put(ws, f"O{rr}", f'=IF($B{rr}="","",SUM(C{rr}:N{rr}))', BOLD, USD)
    rr = r + MAX_TEAMS + 1
    put(ws, f"B{rr}", "unassigned (idle, unallocated)", NOTE)
    for j in range(WINDOW):
        put(ws, f"{CL(3 + j)}{rr}", f'={sumifs(AL("I"), AL("A"), M(j), AL("F"), chr(34) + "unassigned" + chr(34))}', NOTE, USD)
    put(ws, f"O{rr}", f"=SUM(C{rr}:N{rr})", BOLD, USD)
    r = rr + 2
    section(ws, r, "This month by bucket vs budget", 16)
    header(ws, r + 1, ["Treatment", "Bucket", "GPU-hours", "Cost", "$ / GPU-hour", "Budget", "Variance $", "Variance %"])
    for n in range(1, BUCKET_ROWS + 1):
        rr = r + 1 + n
        key = f"INDEX(Data_Buckets!$A:$A,{n}+1)"
        put(ws, f"A{rr}", f"={ix('Data_Buckets', 'C', n)}", NOTE)
        put(ws, f"B{rr}", f"={ix('Data_Buckets', 'B', n)}")
        put(ws, f"C{rr}", f'={sumifs(AL("H"), AL("A"), ASOF, AL("D"), key)}', BLACK, NUM)
        put(ws, f"D{rr}", f'={sumifs(AL("I"), AL("A"), ASOF, AL("D"), key)}', BOLD, USD)
        put(ws, f"E{rr}", f'=IFERROR(D{rr}/C{rr},"")', BLACK, USD2)
        put(ws, f"F{rr}", f'={sumifs(BU("C"), BU("A"), ASOF, BU("B"), key)}', BLACK, USD)
        put(ws, f"G{rr}", f'=IF(F{rr}=0,"",D{rr}-F{rr})', BLACK, USD)
        put(ws, f"H{rr}", f'=IF(F{rr}=0,"",D{rr}/F{rr}-1)', BOLD, PCT)
    ws.conditional_formatting.add(f"H{r + 2}:H{r + 1 + BUCKET_ROWS}", CellIsRule(operator="greaterThan", formula=["0.1"],
                                                                                  fill=PatternFill("solid", fgColor="F4CCCC")))
    widths(ws, {"A": 12, "B": 30, **{CL(3 + j): 11.5 for j in range(WINDOW)}, "O": 13, "P": 8})
    ws.freeze_panes = "C6"


# ------------------------------------------------------------------ Customers
def build_customers(ws, ov):
    title(ws, "Customers: revenue, cost to serve and gross margin",
          "Revenue booked (Data_Revenue) vs what usage bills at list price less discount (Data_Billing). Cost = GPU (Data_Alloc) + third-party "
          "model tokens resold to them (Data_ApiCost). Loaded margin adds a share of idle and platform cost (Overrides).")
    put(ws, "O4", "This month: overhead pool (idle + platform)", NOTE)
    put(ws, "S4", f'={sumifs(AL("I"), AL("A"), ASOF, AL("D"), chr(34) + "idle_reserved" + chr(34))}+{sumifs(AL("I"), AL("A"), ASOF, AL("D"), chr(34) + "platform_dev" + chr(34))}', BOLD, USD)
    put(ws, "O5", "GPU usage base (all GPU spend except idle, platform, unallocated)", NOTE)
    put(ws, "S5", f'={sumifs(AL("I"), AL("A"), ASOF)}-S4-{sumifs(AL("I"), AL("A"), ASOF, AL("D"), chr(34) + "unallocated" + chr(34))}', BOLD, USD)
    put(ws, "O6", "Share of overhead loaded onto customers", NOTE)
    put(ws, "S6", f"={ov['oh_pct']}", BOLD, PCT0)
    put(ws, "A5", '=IF(Start!$I$11<>"OK","Warning: some revenue customers aren\'t on Data_Customers, so they are missing below","")', RED_B)
    has_bill = "COUNT(Data_Billing!$O:$O)>0"
    h = 8
    header(ws, h, ["Customer", "Name", "Revenue booked", "Usage-billed (list less discount)", "Booked minus billed",
                   "GPU: post-training", "GPU: inference", "GPU: evals", "GPU: other", "Third-party models",
                   "Direct cost", "Gross margin", "GM %", "Overhead share", "Loaded cost", "Loaded margin", "Loaded GM %",
                   "GPU-hours", "Cost / revenue"])
    first = h + 1
    BI = lambda c: rng("Data_Billing", c)  # noqa: E731
    for n in range(1, MAX_CUSTOMERS + 1):
        r = h + n
        put(ws, f"A{r}", f"={ix('Data_Customers', 'A', n)}")
        put(ws, f"B{r}", f"={ix('Data_Customers', 'B', n)}")
        gb = lambda b: sumifs(AL("I"), AL("A"), ASOF, AL("E"), f"$A{r}", AL("D"), chr(34) + b + chr(34))  # noqa: E731
        cells = {
            "C": (sumifs(RV("C"), RV("A"), ASOF, RV("B"), f"$A{r}"), USD, BOLD),
            "D": (f'IF({has_bill},{sumifs(BI("O"), BI("A"), ASOF, BI("B"), f"$A{r}")},"")', USD, BLACK),
            "E": (f'IF(D{r}="","",C{r}-D{r})', USD, BLACK),
            "F": (gb("customer_post_training"), USD, BLACK),
            "G": (gb("customer_inference"), USD, BLACK),
            "H": (gb("customer_evals"), USD, BLACK),
            "I": (f'{sumifs(AL("I"), AL("A"), ASOF, AL("E"), f"$A{r}")}-F{r}-G{r}-H{r}', USD, BLACK),
            "J": (sumifs(rng("Data_ApiCost", "D"), rng("Data_ApiCost", "A"), ASOF, rng("Data_ApiCost", "B"), f"$A{r}"), USD, BLACK),
            "K": (f"SUM(F{r}:J{r})", USD, BOLD),
            "L": (f"C{r}-K{r}", USD, BOLD),
            "M": (f'IF(C{r}=0,"",L{r}/C{r})', PCT, BOLD),
            "N": (f"IFERROR(SUM(F{r}:I{r})/$S$5*$S$4*$S$6,0)", USD, BLACK),
            "O": (f"K{r}+N{r}", USD, BLACK),
            "P": (f"C{r}-O{r}", USD, BLACK),
            "Q": (f'IF(C{r}=0,"",P{r}/C{r})', PCT, BLACK),
            "R": (sumifs(AL("H"), AL("A"), ASOF, AL("E"), f"$A{r}"), NUM, BLACK),
            "S": (f'IF(C{r}=0,"",K{r}/C{r})', PCT, BLACK),
        }
        for col, (expr, fmt, font) in cells.items():
            put(ws, f"{col}{r}", f'=IF($A{r}="","",{expr})', font, fmt)
    last = h + MAX_CUSTOMERS
    tr = last + 1
    put(ws, f"A{tr}", "All customers", BOLD)
    for col in "CDEFGHIJKLNOPR":
        put(ws, f"{col}{tr}", f"=SUM({col}{first}:{col}{last})", BOLD, NUM if col == "R" else USD, TOT)
    for col, num in (("M", "L"), ("Q", "P"), ("S", "K")):
        put(ws, f"{col}{tr}", f'=IF(C{tr}=0,"",{num}{tr}/C{tr})', BOLD, PCT, TOT)
    neg = PatternFill("solid", fgColor="F4CCCC")
    for col in ("M", "Q"):
        ws.conditional_formatting.add(f"{col}{first}:{col}{last}", CellIsRule(operator="lessThan", formula=["0"], fill=neg))
    ws.conditional_formatting.add(f"E{first}:E{last}", FormulaRule(formula=[f'AND(ISNUMBER(E{first}),ABS(E{first})>0.02*D{first})'], fill=neg))
    # 12-month trend
    r = tr + 3
    section(ws, r, "Twelve-month trend, all customers", 19)
    month_cols(ws, r + 1, col0=3, label="")
    put(ws, f"B{r + 1}", "", HDR, None, HFILL)
    M = lambda j: f"{CL(3 + j)}${r + 1}"  # noqa: E731
    trend = [("Revenue booked", lambda j: sumifs(RV("C"), RV("A"), M(j)), USD),
             ("Usage-billed revenue", lambda j: sumifs(BI("O"), BI("A"), M(j)), USD),
             ("GPU cost of customer work", lambda j: f'SUMPRODUCT(SUMIFS({AL("I")},{AL("A")},{M(j)},{AL("E")},Data_Customers!$A$2:$A$1000))', USD),
             ("Third-party model cost", lambda j: sumifs(rng("Data_ApiCost", "D"), rng("Data_ApiCost", "A"), M(j)), USD),
             ("Gross margin", lambda j: f'IFERROR(1-({CL(3 + j)}{r + 4}+{CL(3 + j)}{r + 5})/{CL(3 + j)}{r + 2},"")', PCT)]
    for k, (lab, f, fmt) in enumerate(trend, start=2):
        put(ws, f"B{r + k}", lab, BOLD)
        for j in range(WINDOW):
            put(ws, f"{CL(3 + j)}{r + k}", f"={f(j)}", BLACK, fmt)
    # per-customer GM% by month
    r = r + 8
    section(ws, r, "Gross margin by customer and month (GPU + third-party cost)", 19)
    month_cols(ws, r + 1, col0=3, label="")
    put(ws, f"B{r + 1}", "", HDR, None, HFILL)
    M = lambda j: f"{CL(3 + j)}${r + 1}"  # noqa: E731
    for n in range(1, MAX_CUSTOMERS + 1):
        rr = r + 1 + n
        put(ws, f"A{rr}", f"=A{h + n}")
        put(ws, f"B{rr}", f"=B{h + n}")
        for j in range(WINDOW):
            rev = sumifs(RV("C"), RV("A"), M(j), RV("B"), f"$A{rr}")
            cost = (sumifs(AL("I"), AL("A"), M(j), AL("E"), f"$A{rr}") + "+"
                    + sumifs(rng("Data_ApiCost", "D"), rng("Data_ApiCost", "A"), M(j), rng("Data_ApiCost", "B"), f"$A{rr}"))
            put(ws, f"{CL(3 + j)}{rr}", f'=IF($A{rr}="","",IF({rev}=0,"",1-({cost})/{rev}))', BLACK, PCT0)
    ws.conditional_formatting.add(f"C{r + 2}:N{r + 1 + MAX_CUSTOMERS}",
                                  ColorScaleRule(start_type="num", start_value=-0.2, start_color="F8696B", mid_type="num",
                                                 mid_value=0.3, mid_color="FFEB84", end_type="num", end_value=0.7, end_color="63BE7B"))
    widths(ws, {"A": 12, "B": 22, **{CL(3 + j): 12 for j in range(17)}})
    ws.row_dimensions[h].height = 42
    ws.freeze_panes = f"C{h + 1}"


# ------------------------------------------------------------------ Models
def build_models(ws):
    title(ws, "Models: what each model earns vs what it costs to run",
          "Billed = tokens x list price less customer discount (Data_Billing). GPU = customer jobs on that model (Data_Alloc). "
          "Third-party = vendor cost of resold evaluation / grader tokens (Data_ApiCost). Before idle and platform overhead.")
    BI = lambda c: rng("Data_Billing", c)  # noqa: E731
    AC = lambda c: rng("Data_ApiCost", c)  # noqa: E731
    h = 5
    header(ws, h, ["Model", "Slug", "Kind", "Tokens this month (M)", "Billed revenue", "GPU-hours", "GPU cost", "Third-party cost",
                   "Gross margin", "GM %", "Billed per GPU-hour", "GPU cost per GPU-hour", "Sample $/M (list)", "Train $/M (list)"])
    cust = ["customer_post_training", "customer_inference", "customer_evals"]
    for n in range(1, MAX_MODELS + 1):
        r = h + n
        put(ws, f"B{r}", f"={ix('Data_Lists', 'F', n)}")
        pr = lambda col: f"INDEX(Data_Prices!${col}:${col},MATCH($B{r},Data_Prices!$A:$A,0))"  # noqa: E731
        gpu = lambda c: "+".join(sumifs(AL(c), AL("A"), ASOF, AL("J"), f"$B{r}", AL("D"), chr(34) + b + chr(34)) for b in cust)  # noqa: E731
        toks = "+".join(sumifs(BI(c), BI("A"), ASOF, BI("C"), f"$B{r}") for c in "EFGHI")
        cells = {
            "A": (f'IFERROR({pr("B")},$B{r})', None, BOLD),
            "C": (f'IFERROR({pr("C")},"not on price list")', None, BLACK),
            "D": (f"({toks})/1e6", NUM, BLACK),
            "E": (sumifs(BI("O"), BI("A"), ASOF, BI("C"), f"$B{r}"), USD, BOLD),
            "F": (gpu("H"), NUM, BLACK),
            "G": (gpu("I"), USD, BLACK),
            "H": (sumifs(AC("D"), AC("A"), ASOF, AC("C"), f"$B{r}"), USD, BLACK),
            "I": (f"E{r}-G{r}-H{r}", USD, BOLD),
            "J": (f'IF(E{r}=0,"",I{r}/E{r})', PCT, BOLD),
            "K": (f'IF(F{r}=0,"",E{r}/F{r})', USD2, BLACK),
            "L": (f'IF(F{r}=0,"",G{r}/F{r})', USD2, BLACK),
            "M": (f'IFERROR({pr("G")},"")', USD2, NOTE),
            "N": (f'IFERROR(IF({pr("H")}=0,"",{pr("H")}),"")', USD2, NOTE),
        }
        for col, (expr, fmt, font) in cells.items():
            put(ws, f"{col}{r}", f'=IF($B{r}="","",{expr})', font, fmt)
    last = h + MAX_MODELS
    tr = last + 1
    put(ws, f"A{tr}", "All models", BOLD)
    for col in "DEFGHI":
        put(ws, f"{col}{tr}", f"=SUM({col}{h + 1}:{col}{last})", BOLD, NUM if col in "DF" else USD, TOT)
    put(ws, f"J{tr}", f'=IF(E{tr}=0,"",I{tr}/E{tr})', BOLD, PCT, TOT)
    neg = PatternFill("solid", fgColor="F4CCCC")
    ws.conditional_formatting.add(f"I{h + 1}:J{last}", CellIsRule(operator="lessThan", formula=["0"], fill=neg))
    ws.conditional_formatting.add(f"C{h + 1}:C{last}", FormulaRule(formula=[f'C{h + 1}="not on price list"'], fill=neg))
    # revenue by product
    r = tr + 2
    section(ws, r, "This month's billed revenue by product", 14)
    header(ws, r + 1, ["Product", "Billed revenue", "Share", "What it is"])
    prods = [("train", "Training tokens (and the sampling / prefill inside training runs)"),
             ("deploy", "Deployed models, per token; no hourly charge, so idle serving GPUs are our cost"),
             ("eval", "Evaluating a trainable model (same rates, no train charge)"),
             ("grade", "Third-party evaluation / grader models resold per token"),
             ("sandbox", "Sandbox CPU-hours and GiB-hours"),
             ("storage", "Trace storage above the free allowance")]
    for k, (prod, what) in enumerate(prods, start=2):
        rr = r + k
        put(ws, f"A{rr}", prod)
        put(ws, f"B{rr}", f'={sumifs(BI("O"), BI("A"), ASOF, BI("D"), chr(34) + prod + chr(34))}', BOLD, USD)
        put(ws, f"C{rr}", f"=IFERROR(B{rr}/SUM($B${r + 2}:$B${r + 1 + len(prods)}),0)", BLACK, PCT)
        put(ws, f"D{rr}", what, NOTE)
    # GM by model and month
    r = r + len(prods) + 3
    section(ws, r, "Gross margin by model and month", 14)
    month_cols(ws, r + 1, col0=3, label="")
    put(ws, f"A{r + 1}", "Model", HDR, None, HFILL)
    put(ws, f"B{r + 1}", "Slug", HDR, None, HFILL)
    M = lambda j: f"{CL(3 + j)}${r + 1}"  # noqa: E731
    for n in range(1, MAX_MODELS + 1):
        rr = r + 1 + n
        put(ws, f"A{rr}", f"=A{h + n}")
        put(ws, f"B{rr}", f"=B{h + n}", NOTE)
        for j in range(WINDOW):
            bill = sumifs(BI("O"), BI("A"), M(j), BI("C"), f"$B{rr}")
            cost = "+".join([sumifs(AL("I"), AL("A"), M(j), AL("J"), f"$B{rr}", AL("D"), chr(34) + b + chr(34)) for b in cust]
                            + [sumifs(AC("D"), AC("A"), M(j), AC("C"), f"$B{rr}")])
            put(ws, f"{CL(3 + j)}{rr}", f'=IF($B{rr}="","",IF({bill}=0,"",1-({cost})/{bill}))', BLACK, PCT0)
    ws.conditional_formatting.add(f"C{r + 2}:N{r + 1 + MAX_MODELS}",
                                  ColorScaleRule(start_type="num", start_value=-0.2, start_color="F8696B", mid_type="num",
                                                 mid_value=0.3, mid_color="FFEB84", end_type="num", end_value=0.7, end_color="63BE7B"))
    # price list
    r = r + MAX_MODELS + 3
    section(ws, r, "Price list in use ($ per million tokens), from Data_Prices", 14)
    put(ws, f"F{r}", "Source: docs.trajectory.ai/pricing. Token volumes in the example are synthetic.", NOTE, fill=SEC)
    header(ws, r + 1, ["Model", "Slug", "Kind", "Prefill", "Cached prefill", "Cache write", "Sample", "Train"])
    for n in range(1, 41):
        rr = r + 1 + n
        for col, src in zip("ABCDEFGH", "BACDEFGH"):
            put(ws, f"{col}{rr}", f"={ix('Data_Prices', src, n)}", NOTE if col == "B" else BLACK, None if col in "ABC" else USD2)
    widths(ws, {"A": 24, "B": 34, "C": 12, **{CL(4 + j): 13 for j in range(11)}})
    ws.row_dimensions[h].height = 30
    ws.freeze_panes = f"C{h + 1}"


# ------------------------------------------------------------------ Utilization
def build_utilization(ws):
    title(ws, "Utilization", "Reserved capacity vs use. On-demand hours on a GPU type that also had idle reserved hours could have run for the contract price.")
    h = 5
    header(ws, h, ["Provider", "GPU", "Reserved GPUs (month end)", "Reserved hours", "Used hours", "Used of reserved",
                   "Idle hours", "Idle $", "Above-reservation hours", "Above-reservation $", "$ per used GPU-hour",
                   "Could have used idle reserved (hours)", "Savings if shifted"])
    for n in range(1, MAX_POOLS + 1):
        r = h + n
        put(ws, f"A{r}", f"={ix('Data_Lists', 'C', n)}")
        put(ws, f"B{r}", f"={ix('Data_Lists', 'D', n)}")
        pf = lambda col: sumifs(PO(col), PO("A"), ASOF, PO("B"), f"$A{r}", PO("C"), f"$B{r}")  # noqa: E731
        f = {
            "C": (f'SUMPRODUCT(({KC("B")}=$A{r})*({KC("C")}=$B{r})*({KC("D")}<={EOM})*({KC("E")}>={EOM})*{KC("F")})', NUM),
            "D": (pf("D"), NUM), "E": (pf("E"), NUM),
            "F": (f'IF(D{r}=0,"on demand",1-G{r}/D{r})', PCT),
            "G": (pf("G"), NUM), "H": (pf("J"), USD), "I": (pf("F"), NUM), "J": (pf("I"), USD),
            "K": (f'IFERROR({pf("K")}/E{r},"")', USD2),
            "L": (f'IF(D{r}>0,"",MIN(I{r},{sumifs(PO("G"), PO("A"), ASOF, PO("C"), f"$B{r}")}))', NUM),
            "M": (f'IF(OR(L{r}="",L{r}=0),"",L{r}*IFERROR(J{r}/I{r},0))', USD),
        }
        for col, (expr, fmt) in f.items():
            put(ws, f"{col}{r}", f'=IF($A{r}="","",{expr})', BOLD if col in "FM" else BLACK, fmt)
    last = h + MAX_POOLS
    tr = last + 1
    put(ws, f"A{tr}", "Total", BOLD)
    for col in "CDEGHIJLM":
        put(ws, f"{col}{tr}", f"=SUM({col}{h + 1}:{col}{last})", BOLD, USD if col in "HJM" else NUM, TOT)
    put(ws, f"F{tr}", f'=IFERROR(1-G{tr}/D{tr},"")', BOLD, PCT, TOT)
    ws.conditional_formatting.add(f"F{h + 1}:F{last}", CellIsRule(operator="lessThan", formula=["0.85"], fill=PatternFill("solid", fgColor="FCE5CD")))
    put(ws, f"A{tr + 1}", "Shifting assumes jobs can move between providers of the same GPU type in the same month. Treat it as an upper bound.", NOTE)
    r = tr + 3
    section(ws, r, "Share of reserved hours used, by month", 15)
    month_cols(ws, r + 1, col0=3, label="")
    put(ws, f"A{r + 1}", "Provider", HDR, None, HFILL)
    put(ws, f"B{r + 1}", "GPU", HDR, None, HFILL)
    M = lambda j: f"{CL(3 + j)}${r + 1}"  # noqa: E731
    for n in range(1, MAX_POOLS + 1):
        rr = r + 1 + n
        put(ws, f"A{rr}", f"=A{h + n}")
        put(ws, f"B{rr}", f"=B{h + n}")
        for j in range(WINDOW):
            res = sumifs(PO("D"), PO("A"), M(j), PO("B"), f"$A{rr}", PO("C"), f"$B{rr}")
            idle = sumifs(PO("G"), PO("A"), M(j), PO("B"), f"$A{rr}", PO("C"), f"$B{rr}")
            put(ws, f"{CL(3 + j)}{rr}", f'=IF($A{rr}="","",IF({res}=0,"",1-{idle}/{res}))', BLACK, PCT0)
    ws.conditional_formatting.add(f"C{r + 2}:N{r + 1 + MAX_POOLS}",
                                  ColorScaleRule(start_type="num", start_value=0.6, start_color="F8696B", mid_type="num",
                                                 mid_value=0.85, mid_color="FFEB84", end_type="num", end_value=1, end_color="63BE7B"))
    rr = r + MAX_POOLS + 3
    put(ws, f"B{rr}", "On-demand + overage $", BOLD)
    for j in range(WINDOW):
        put(ws, f"{CL(3 + j)}{rr}", f'={sumifs(PO("I"), PO("A"), M(j))}', BOLD, USD)
    put(ws, f"B{rr + 1}", "Idle reserved $", BOLD)
    for j in range(WINDOW):
        put(ws, f"{CL(3 + j)}{rr + 1}", f'={sumifs(PO("J"), PO("A"), M(j))}', BOLD, USD)
    widths(ws, {"A": 12, "B": 8, **{CL(3 + j): 12 for j in range(12)}})
    for col in "CIL":
        ws.column_dimensions[col].width = 14
    ws.row_dimensions[h].height = 42
    ws.freeze_panes = f"C{h + 1}"


# ------------------------------------------------------------------ Commitments
def build_commitments(ws):
    title(ws, "Commitments", "Every compute contract, its notice deadline, what is still owed, and how well it has been used. Sorted by end date.")
    put(ws, "J4", "Decision window, days", NOTE)
    put(ws, "L4", 60, BLUE, "0", YEL)
    h = 6
    header(ws, h, ["Contract", "Provider", "GPU", "Start", "End", "GPUs", "$ / GPU-hour", "Overage $ / hr", "Monthly commitment",
                   "Notice days", "Notice due", "Days left to give notice", "Status", "Still owed after this month",
                   "Used of reserved, last 3 months", "Above-reservation hours on this GPU type, last 3 months", "Suggested action"])
    for n in range(1, MAX_CONTRACTS + 1):
        r = h + n
        src = {"A": "A", "B": "B", "C": "C", "D": "D", "E": "E", "F": "F", "G": "G", "H": "H", "J": "I"}
        fmts = {"D": DATEF, "E": DATEF, "F": NUM, "G": USD2, "H": USD2, "J": "0"}
        for col, s in src.items():
            put(ws, f"{col}{r}", f"={ix('Data_Contracts', s, n)}", BLACK, fmts.get(col))
        a = f'$A{r}="",$B{r}=""'
        three = f'{PO("A")},">="&EDATE({ASOF},-2),{PO("A")},"<="&{ASOF}'
        res3 = f'SUMIFS({PO("D")},{PO("B")},$B{r},{PO("C")},$C{r},{three})'
        idle3 = f'SUMIFS({PO("G")},{PO("B")},$B{r},{PO("C")},$C{r},{three})'
        f = {
            "I": (f"F{r}*G{r}*24*365/12", USD),
            "K": (f"E{r}-N(J{r})", DATEF),
            "L": (f"K{r}-{EOM}", "0"),
            "M": (f'IF(E{r}<{EOM},"Ended",IF(L{r}<0,"Notice date passed",IF(L{r}<=$L$4,"Decide now","OK")))', None),
            "N": (f"F{r}*G{r}*24*MAX(0,E{r}-{EOM})", USD),
            "O": (f'IFERROR(1-{idle3}/{res3},"")', PCT0),
            "P": (f'SUMIFS({PO("F")},{PO("C")},$C{r},{three})', NUM),
            "Q": (f'IF(E{r}<{EOM},"",IF(O{r}="","No usage data",IF(AND(O{r}<0.85,P{r}>0.1*{res3}),"Fix scheduling first: "&TEXT(1-O{r},"0%")&" idle while buying "&UPPER($C{r})&" hours on demand",'
                  f'IF(O{r}<0.85,"Shrink at renewal: "&TEXT(1-O{r},"0%")&" of it sat idle",'
                  f'IF(P{r}>0.1*{res3},"Grow it: steady demand above the reservation","Renew as is")))))', None),
        }
        for col, (expr, fmt) in f.items():
            put(ws, f"{col}{r}", f'=IF(OR({a}),"",{expr})', BOLD if col in "MQ" else BLACK, fmt)
    last = h + MAX_CONTRACTS
    put(ws, f"H{last + 1}", "Total", BOLD)
    put(ws, f"I{last + 1}", f"=SUMIF(M{h + 1}:M{last},\"<>Ended\",I{h + 1}:I{last})", BOLD, USD, TOT)
    put(ws, f"N{last + 1}", f"=SUM(N{h + 1}:N{last})", BOLD, USD, TOT)
    ws.conditional_formatting.add(f"M{h + 1}:M{last}", FormulaRule(formula=[f'OR(M{h + 1}="Decide now",M{h + 1}="Notice date passed")'],
                                                                  fill=PatternFill("solid", fgColor="F4CCCC")))
    put(ws, f"A{last + 3}", "Monthly commitment uses 365/12 days. 'Still owed' assumes the contract runs to its end date at the reserved rate. "
                            "Suggested action is a starting point for the negotiation, not a decision.", NOTE)
    widths(ws, {"A": 13, "B": 11, "C": 6, "D": 11, "E": 11, "F": 7, "G": 9, "H": 9, "I": 13, "J": 7, "K": 11, "L": 10, "M": 16,
                "N": 15, "O": 11, "P": 15, "Q": 42})
    ws.row_dimensions[h].height = 56
    ws.freeze_panes = f"B{h + 1}"


# ------------------------------------------------------------------ Forecast
def build_forecast(ws, ov):
    title(ws, "Forecast and runway",
          "Next three months. Demand (GPU-hours) grows from this month; reserved capacity comes from contracts; demand above it is bought at the overflow rate. All GPU types pooled.")
    h = 5
    header(ws, h, ["", "", "This month (actual)", "+1 month", "+2 months", "+3 months", "3-month total"])
    put(ws, f"C{h + 1}", f"={ASOF}", BOLD, MONF)
    for k in (1, 2, 3):
        put(ws, f"{CL(3 + k)}{h + 1}", f"=EDATE({ASOF},{k})", BOLD, MONF)
    # contract helper block (bottom of sheet): reserved hours and cost per forecast month
    hb = 60
    section(ws, hb, "Helper: reserved GPU-hours and cost by contract and month (renewal setting on Overrides applies)", 12)
    header(ws, hb + 1, ["Contract", "GPUs", "$ / hr", "Start", "End used", "Hours +1", "Hours +2", "Hours +3", "Cost +1", "Cost +2", "Cost +3"])
    for n in range(1, MAX_CONTRACTS + 1):
        r = hb + 1 + n
        put(ws, f"A{r}", f"={ix('Data_Contracts', 'A', n)}")
        put(ws, f"B{r}", f"=N(INDEX(Data_Contracts!$F:$F,{n}+1))", BLACK, NUM)
        put(ws, f"C{r}", f"=N(INDEX(Data_Contracts!$G:$G,{n}+1))", BLACK, USD2)
        put(ws, f"D{r}", f"=N(INDEX(Data_Contracts!$D:$D,{n}+1))", BLACK, DATEF)
        put(ws, f"E{r}", f"=IF(AND({ov['renew']}=1,N(INDEX(Data_Contracts!$E:$E,{n}+1))>={EOM}),DATE(2099,12,31),N(INDEX(Data_Contracts!$E:$E,{n}+1)))", BLACK, DATEF)
        for k in (1, 2, 3):
            m = f"${CL(3 + k)}${h + 1}"
            put(ws, f"{CL(5 + k)}{r}", f"=IF(B{r}=0,0,B{r}*24*MAX(0,MIN(E{r},EOMONTH({m},0))-MAX(D{r},{m})+1))", BLACK, NUM)
            put(ws, f"{CL(8 + k)}{r}", f"={CL(5 + k)}{r}*C{r}", BLACK, USD)
    hl = hb + 1 + MAX_CONTRACTS
    res_h = lambda k: f"SUM({CL(5 + k)}${hb + 2}:{CL(5 + k)}${hl})"  # noqa: E731
    res_c = lambda k: f"SUM({CL(8 + k)}${hb + 2}:{CL(8 + k)}${hl})"  # noqa: E731
    used0 = sumifs(PO("E"), PO("A"), ASOF)
    put(ws, f"B{h + 2}", "Share of demand above the reservation this month (held constant)", NOTE, wrap=True)
    put(ws, f"C{h + 2}", f'=IFERROR({sumifs(PO("F"), PO("A"), ASOF)}/{used0},0)', BOLD, PCT)
    ws.row_dimensions[h + 2].height = 26
    s0 = f"$C${h + 2}"
    r = h + 4
    starts = {}
    for name, g in (("Low", ov["g_low"]), ("Base", ov["g_base"]), ("High", ov["g_high"])):
        section(ws, r, f'="{name} case: demand grows "&TEXT({g},"0.0%")&" a month"', 7)
        starts[name] = r
        rows = [
            ("Demand, GPU-hours", f"={used0}", lambda k: f"={used0}*(1+{g})^{k}", NUM),
            ("Reserved GPU-hours", f'={sumifs(PO("D"), PO("A"), ASOF)}', lambda k: f"={res_h(k)}", NUM),
            ("Above reservation, GPU-hours", f'={sumifs(PO("F"), PO("A"), ASOF)}',
             lambda k: f"={CL(3 + k)}{r + 1}*{s0}+MAX(0,{CL(3 + k)}{r + 1}*(1-{s0})-{CL(3 + k)}{r + 2})", NUM),
            ("Idle reserved, GPU-hours", f'={sumifs(PO("G"), PO("A"), ASOF)}',
             lambda k: f"=MAX(0,{CL(3 + k)}{r + 2}-{CL(3 + k)}{r + 1}*(1-{s0}))", NUM),
            ("Committed (reserved) cost", f'={sumifs(PO("H"), PO("A"), ASOF)}', lambda k: f"={res_c(k)}", USD),
            ("Overflow cost", f'={sumifs(PO("I"), PO("A"), ASOF)}', lambda k: f"={CL(3 + k)}{r + 3}*{ov['over_rate']}", USD),
            ("Total compute", f"=C{r + 5}+C{r + 6}", lambda k: f"={CL(3 + k)}{r + 5}+{CL(3 + k)}{r + 6}", USD),
            ("Compute budget", f'={sumifs(BU("C"), BU("A"), ASOF)}', lambda k: f'={sumifs(BU("C"), BU("A"), f"{CL(3 + k)}${h + 1}")}', USD),
            ("vs budget", f'=IF(C{r + 8}=0,"",C{r + 7}/C{r + 8}-1)', lambda k: f'=IF({CL(3 + k)}{r + 8}=0,"",{CL(3 + k)}{r + 7}/{CL(3 + k)}{r + 8}-1)', PCT),
        ]
        for i, (lab, actual, fut, fmt) in enumerate(rows, start=1):
            rr = r + i
            put(ws, f"B{rr}", lab, BOLD if lab == "Total compute" else BLACK)
            put(ws, f"C{rr}", actual, NOTE if lab != "Total compute" else BOLD, fmt)
            for k in (1, 2, 3):
                put(ws, f"{CL(3 + k)}{rr}", fut(k), BOLD if lab == "Total compute" else BLACK, fmt)
            if fmt != PCT:
                put(ws, f"G{rr}", f"=SUM(D{rr}:F{rr})", BOLD, fmt)
        r += len(rows) + 2
    # runway
    section(ws, r, "Runway", 7)
    rv0 = sumifs(RV("C"), RV("A"), ASOF)
    put(ws, f"B{r + 1}", "Revenue (grows at the Overrides rate)")
    put(ws, f"C{r + 1}", f"={rv0}", NOTE, USD)
    for k in (1, 2, 3):
        put(ws, f"{CL(3 + k)}{r + 1}", f"={rv0}*(1+{ov['rev_g']})^{k}", BLACK, USD)
    put(ws, f"B{r + 2}", "Spend other than compute")
    for k in (0, 1, 2, 3):
        put(ws, f"{CL(3 + k)}{r + 2}", f"={ov['burn']}", BLACK, USD)
    header(ws, r + 4, ["", "Scenario", "Avg compute / month", "Avg net burn / month", "Runway, months", "Cash", ""])
    for i, name in enumerate(("Low", "Base", "High")):
        rr = r + 5 + i
        tot = starts[name] + 7
        put(ws, f"B{rr}", name, BOLD)
        put(ws, f"C{rr}", f"=AVERAGE(D{tot}:F{tot})", BLACK, USD)
        put(ws, f"D{rr}", f"=C{rr}+AVERAGE(D{r + 2}:F{r + 2})-AVERAGE(D{r + 1}:F{r + 1})", BLACK, USD)
        put(ws, f"E{rr}", f'=IF({ov["cash"]}=0,"",IF(D{rr}<=0,"Cash-flow positive",{ov["cash"]}/D{rr}))', BOLD, '0.0')
        put(ws, f"F{rr}", f"={ov['cash']}", NOTE, USD)
    put(ws, f"B{r + 9}", "Runway = cash / average net burn over the next three months. Cash and other spend are inputs on the Overrides tab.", NOTE)
    widths(ws, {"A": 4, "B": 34, "C": 17, "D": 15, "E": 15, "F": 15, "G": 15, "H": 12, "I": 12, "J": 12, "K": 12})
    ws.freeze_panes = f"C{h + 2}"
    return {"next": f"Forecast!$D${starts['Base'] + 7}", "runway": f"Forecast!$E${r + 6}"}


# ------------------------------------------------------------------ Runs
def build_runs(ws, ov):
    title(ws, "Runs", "Runs in the registry that ran this month or last: planned vs actual GPU-hours over the run's life.")
    h = 5
    header(ws, h, ["Run", "Bucket", "Customer", "Team", "Planned GPU-hours", "Actual GPU-hours", "Of plan", "Cost to date",
                   "Cost this month", "First day", "Last day", "Status", "Description"])
    src = {"A": "A", "B": "B", "C": "C", "D": "D", "E": "E", "F": "F", "H": "G", "I": "H", "J": "I", "K": "J", "M": "K"}
    fmts = {"E": NUM, "F": NUM, "H": USD, "I": USD, "J": DATEF, "K": DATEF}
    for n in range(1, MAX_RUNS + 1):
        r = h + n
        for col, s in src.items():
            put(ws, f"{col}{r}", f"={ix('Data_Runs', s, n)}", BLACK, fmts.get(col))
        put(ws, f"G{r}", f'=IF(OR(A{r}="",N(E{r})=0),"",F{r}/E{r})', BOLD, PCT0)
        put(ws, f"L{r}", f'=IF(A{r}="","",IF(AND(G{r}<>"",G{r}>1+{ov["run_over"]}),"Over plan",IF(K{r}>=EOMONTH({ASOF},0)-1,"Running","Finished")))', BOLD)
    last = h + MAX_RUNS
    ws.conditional_formatting.add(f"L{h + 1}:L{last}", FormulaRule(formula=[f'L{h + 1}="Over plan"'], fill=PatternFill("solid", fgColor="F4CCCC")))
    ws.conditional_formatting.add(f"G{h + 1}:G{last}", CellIsRule(operator="greaterThan", formula=["1"], fill=PatternFill("solid", fgColor="FCE5CD")))
    widths(ws, {"A": 9, "B": 22, "C": 11, "D": 13, "E": 11, "F": 11, "G": 8, "H": 12, "I": 12, "J": 11, "K": 11, "L": 11, "M": 40})
    ws.row_dimensions[h].height = 30
    ws.freeze_panes = f"B{h + 1}"


# ------------------------------------------------------------------ Classification
def build_classification(ws):
    title(ws, "Classification", "How each job got its bucket. Jev answers first; only jobs below the threshold go to the LLM. Fix anything in yellow, then add the tag_map line so it never reaches a model again.")
    put(ws, "A4", f'="Threshold "&TEXT({P("classifier_threshold")},"0%")&".  Jev: "&{P("jev_mode")}&".  LLM: "&{P("llm_mode")}&".  Model cost for this close: "&TEXT({P("classifier_cost_usd")},"$#,##0.00")', BOLD)
    h = 6
    header(ws, h, ["Method", "Tag sets", "GPU-hours this month", "Cost this month", "Share of cost", "", "Order"])
    methods = [("registry", "1. Run registry"), ("rule", "2. tag_map rule"), ("jev", "4. Jev"), ("llm", "5. LLM fallback"),
               ("unallocated", "6. Unallocated"), ("derived", "Idle (no job)")]
    for k, (m, lab) in enumerate(methods, start=1):
        r = h + k
        q = chr(34) + m + chr(34)
        put(ws, f"A{r}", lab)
        put(ws, f"B{r}", f'={sumifs(rng("Data_ClassMethod", "B"), rng("Data_ClassMethod", "A"), q)}', BLACK, NUM)
        put(ws, f"C{r}", f'={sumifs(AL("H"), AL("A"), ASOF, AL("G"), q)}', BLACK, NUM)
        put(ws, f"D{r}", f'={sumifs(AL("I"), AL("A"), ASOF, AL("G"), q)}', BOLD, USD)
        put(ws, f"E{r}", f"=IFERROR(D{r}/SUM($D${h + 1}:$D${h + len(methods)}),0)", BLACK, PCT)
    put(ws, f"G{h + 1}", "Cached answers from earlier closes count under Jev / LLM.", NOTE)
    r0 = h + len(methods) + 2
    section(ws, r0, "Jobs placed by a model or not placed at all (biggest first), then the rest", 21)
    hh = r0 + 1
    header(ws, hh, ["Job name", "Namespace", "Submitted by", "Run", "Bucket", "Customer", "Method", "Confidence", "Jev said",
                    "Jev p", "LLM said", "LLM conf.", "Review?", "GPU-hours", "Cost this month", "Reason",
                    "Correct bucket", "Correct customer", "tag_map line to add"])
    src = {"A": "A", "B": "B", "C": "D", "D": "E", "E": "F", "F": "G", "G": "I", "H": "J", "I": "K", "J": "L", "K": "M",
           "L": "N", "M": "O", "N": "P", "O": "Q", "P": "R"}
    fmts = {"H": PCT0, "J": PCT0, "L": PCT0, "N": NUM, "O": USD}
    bdv = DataValidation(type="list", formula1=BK, allow_blank=True, showErrorMessage=True,
                         errorTitle="Bucket", error="Pick a bucket from the list.")
    ws.add_data_validation(bdv)
    for n in range(1, MAX_CLASS + 1):
        r = hh + n
        for col, s in src.items():
            put(ws, f"{col}{r}", f"={ix('Data_Class', s, n)}", BLACK, fmts.get(col))
        ws[f"Q{r}"].fill = YEL
        ws[f"R{r}"].fill = YEL
        bdv.add(f"Q{r}")
        put(ws, f"S{r}", f'=IF(OR(A{r}="",Q{r}=""),"","job_name,"&A{r}&","&Q{r}&","&LOWER(R{r})&",,reviewed in close")', NOTE)
    last = hh + MAX_CLASS
    ws.conditional_formatting.add(f"A{hh + 1}:P{last}", FormulaRule(formula=[f'$M{hh + 1}=TRUE'], fill=PatternFill("solid", fgColor="FCE5CD")))
    ws.conditional_formatting.add(f"G{hh + 1}:G{last}", FormulaRule(formula=[f'G{hh + 1}="unallocated"'], fill=PatternFill("solid", fgColor="F4CCCC")))
    widths(ws, {"A": 22, "B": 11, "C": 12, "D": 8, "E": 20, "F": 10, "G": 11, "H": 9, "I": 20, "J": 7, "K": 20, "L": 8,
                "M": 8, "N": 10, "O": 12, "P": 60, "Q": 20, "R": 14, "S": 50})
    ws.row_dimensions[hh].height = 30
    ws.freeze_panes = f"B{hh + 1}"
