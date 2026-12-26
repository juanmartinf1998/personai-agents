"""Generates FICTITIOUS sample data to try the finance assistant and record demos.

Creates:
  web/samples/sample-finance.json       categorized transactions (“Use sample data” button)
  web/samples/sample-statement.xlsx     bank-style Excel statement (downloadable from the app)
  examples/sample-statement.csv         US-style CSV statement to test importing
  examples/sample-statement.xlsx        same Excel file

Usage: python tools/make_samples.py
"""

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

random.seed(42)
ROOT = Path(__file__).resolve().parents[1]
MONTHS = [(2026, 8), (2026, 9), (2026, 10), (2026, 11)]

FIXED = [  # day, description, amount, category
    (1, "PAYROLL DIRECT DEP ACME CORP", 5200.00, "Income"),
    (3, "RENT PAYMENT - OAK STREET APTS", -1650.00, "Housing"),
    (7, "NETFLIX.COM", -15.49, "Subscriptions"),
    (8, "SPOTIFY USA", -11.99, "Subscriptions"),
    (10, "PG&E ELECTRIC AUTOPAY", -86.40, "Utilities"),
    (12, "COMCAST XFINITY INTERNET", -79.99, "Utilities"),
    (14, "VERIZON WIRELESS", -65.00, "Utilities"),
    (15, "BLUE SHIELD HEALTH PREMIUM", -310.00, "Health"),
    (20, "MONTHLY MAINTENANCE FEE", -12.00, "Taxes & fees"),
]
VARIABLE = [  # descriptions, amount range, times per month, category
    (["WHOLE FOODS MKT #102", "TRADER JOE'S #55", "SAFEWAY #1290", "COSTCO WHSE #8"], (35, 180), (6, 9),
     "Groceries"),
    (["DOORDASH*BURGERS", "UBER EATS*SUSHI", "STARBUCKS #2231", "JOE'S PIZZA"], (8, 55), (5, 10),
     "Dining & delivery"),
    (["UBER *TRIP", "LYFT *RIDE", "SHELL OIL 5741", "CITY PARKING"], (6, 65), (6, 10), "Transportation"),
    (["CVS/PHARMACY #911", "WALGREENS #407"], (9, 45), (1, 3), "Health"),
    (["AMAZON.COM*MK2", "BEST BUY #301", "TARGET #1876"], (20, 240), (1, 3), "Shopping"),
    (["AMC THEATRES", "STEAM PURCHASE", "TICKETMASTER"], (12, 90), (1, 2), "Entertainment"),
    (["UDEMY COURSE", "BARNES & NOBLE BOOKSTORE"], (12, 45), (0, 1), "Education"),
]

rows = []
for y, m in MONTHS:
    last_day = ((date(y, m % 12 + 1, 1) if m < 12 else date(y + 1, 1, 1)) - timedelta(days=1)).day
    for day, desc, amount, cat in FIXED:
        drift = 1 + (m - 8) * 0.03  # bills creep up a little each month
        value = amount if cat in ("Income", "Housing") else round(amount * drift, 2)
        rows.append((date(y, m, day), desc, value, cat))
    for descs, (lo, hi), (nmin, nmax), cat in VARIABLE:
        boost = 1.35 if (cat == "Dining & delivery" and m == 11) else 1.0  # November: more takeout
        for _ in range(random.randint(nmin, nmax) + (2 if boost > 1 else 0)):
            d = date(y, m, random.randint(1, last_day))
            rows.append((d, random.choice(descs), -round(random.uniform(lo, hi) * boost, 2), cat))
    if m == 10:
        rows.append((date(y, m, 18), "DELTA AIR LINES TICKET", -486.00, "Travel"))
        rows.append((date(y, m, 25), "ZELLE FROM CLIENT - FREELANCE WEB", 900.00, "Income"))
    rows.append((date(y, m, random.randint(16, 26)), "VENMO PAYMENT TO JOHN D", -60.00, "Transfers"))

rows.sort(key=lambda r: r[0])
data = [{"date": d.isoformat(), "description": desc, "amount": amt, "category": cat} for d, desc, amt, cat in rows]
(ROOT / "web" / "samples").mkdir(exist_ok=True)
(ROOT / "examples").mkdir(exist_ok=True)
(ROOT / "web" / "samples" / "sample-finance.json").write_text(json.dumps(data, indent=0))

# ---------- US-style CSV ----------
with open(ROOT / "examples" / "sample-statement.csv", "w", newline="", encoding="utf-8") as f:
    f.write("SAMPLE BANK - FICTITIOUS DATA\nChecking account ****0000\n\n")
    w = csv.writer(f)
    w.writerow(["Date", "Description", "Debit", "Credit", "Balance"])
    balance = 2500.0
    for d, desc, amt, _ in rows:
        balance += amt
        w.writerow([d.strftime("%m/%d/%Y"), desc, f"{-amt:,.2f}" if amt < 0 else "",
                    f"{amt:,.2f}" if amt > 0 else "", f"{balance:,.2f}"])

# ---------- Online-banking style Excel ----------
wb = Workbook()
ws = wb.active
ws.title = "Transactions"
ws["A1"] = "SAMPLE BANK INC. — FICTITIOUS DATA FOR DEMOS"
ws["A1"].font = Font(bold=True, size=13, color="1F3A8A")
ws["A2"] = "Checking account · ****0000 · Holder: Demo User"
ws["A3"] = f"Period: 08/01/2026 to 11/30/2026 · {len(rows)} transactions"
ws["A2"].font = ws["A3"].font = Font(color="555555")
header_row = 5
thin = Side(style="thin", color="D0D5E0")
for col, title in enumerate(["Date", "Description", "Debit", "Credit", "Balance"], 1):
    cell = ws.cell(row=header_row, column=col, value=title)
    cell.font = Font(bold=True, color="FFFFFF")
    cell.fill = PatternFill("solid", fgColor="1F3A8A")
    cell.alignment = Alignment(horizontal="center")
balance = 2500.0
money = '#,##0.00;[Red]-#,##0.00'
for i, (d, desc, amt, _) in enumerate(rows, start=header_row + 1):
    balance += amt
    ws.cell(row=i, column=1, value=d).number_format = "MM/DD/YYYY"
    ws.cell(row=i, column=2, value=desc)
    ws.cell(row=i, column=3 if amt < 0 else 4, value=abs(amt)).number_format = money
    ws.cell(row=i, column=5, value=round(balance, 2)).number_format = money
    for col in range(1, 6):
        ws.cell(row=i, column=col).border = Border(bottom=thin)
last = header_row + len(rows) + 2
ws.cell(row=last, column=2, value="Closing balance").font = Font(bold=True)
ws.cell(row=last, column=5, value=round(balance, 2)).number_format = money
for col, width in zip("ABCDE", (13, 42, 13, 13, 14), strict=True):
    ws.column_dimensions[col].width = width
ws.freeze_panes = f"A{header_row + 1}"
for path in (ROOT / "examples" / "sample-statement.xlsx", ROOT / "web" / "samples" / "sample-statement.xlsx"):
    wb.save(path)
print(f"{len(rows)} transactions generated")
