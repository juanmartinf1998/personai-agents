"""Reads bank statements (CSV or Excel) and normalizes them into transactions.

Output format for each transaction:
    {"date": "2026-11-03", "description": "WALMART #123", "amount": -152.30, "category": None}
Negative amount = expense, positive = income.

Works with US/UK formats (1,234.56 · MM/DD/YYYY) and European/Latin American ones
(1.234,56 · DD/MM/YYYY), with title rows above the table and with separate debit/credit columns.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

MAX_ROWS = 20_000

# Header keywords in English and Spanish, so statements from both kinds of banks work.
KEYWORDS = {
    "date": ["date", "fecha", "posted", "dia"],
    "description": [
        "description", "details", "memo", "payee", "merchant", "narrative", "reference", "transaction",
        "descripcion", "concepto", "detalle", "movimiento", "referencia", "comercio", "establecimiento",
    ],
    "amount": ["amount", "value", "total", "monto", "importe", "valor"],
    "debit": ["debit", "withdrawal", "money out", "paid out", "debito", "egreso", "cargo", "retiro"],
    "credit": ["credit", "deposit", "money in", "paid in", "credito", "ingreso", "abono", "deposito"],
}
EXCLUDE = ["balance", "saldo"]


def normalize_text(text: Any) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text).strip().lower()


@dataclass
class Mapping:
    date: str | None = None
    description: str | None = None
    amount: str | None = None
    debit: str | None = None
    credit: str | None = None

    @property
    def complete(self) -> bool:
        return bool(self.date and self.description and (self.amount or self.debit or self.credit))

    def as_dict(self) -> dict[str, str | None]:
        return dict(self.__dict__)


@dataclass
class ImportResult:
    transactions: list[dict[str, Any]]
    mapping: Mapping
    warnings: list[str] = field(default_factory=list)


# ---------- Amounts ----------

def parse_amount(value: Any) -> float | None:
    """Turns '1,234.56', '1.234,56', '-$ 1,234.56', '(500)', '1234' or 15.5 into a float."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return None if pd.isna(value) else float(value)
    s = str(value).strip()
    if not s or s.lower() in {"nan", "none", "-"}:
        return None
    negative = (s.startswith("(") and s.endswith(")")) or "-" in s or s.lower().endswith(("db", "dr"))
    s = re.sub(r"[^\d.,]", "", s)
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        # Whichever separator comes last is the decimal one.
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        s = s.replace(",", ".") if len(parts) == 2 and len(parts[1]) in (1, 2) else s.replace(",", "")
    elif s.count(".") > 1 or (s.count(".") == 1 and len(s.split(".")[1]) == 3 and len(s.split(".")[0]) <= 3):
        s = s.replace(".", "")  # '1.234' or '1.234.567' are thousands
    try:
        number = float(s)
    except ValueError:
        return None
    return -number if negative else number


# ---------- Dates ----------

def detect_day_first(values: pd.Series) -> bool:
    """Decides between DD/MM and MM/DD by looking for a component greater than 12."""
    first_big = second_big = 0
    for v in values.head(500):
        m = re.match(r"^\s*(\d{1,2})[/.\-](\d{1,2})[/.\-]\d{2,4}", str(v))
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        first_big += a > 12
        second_big += b > 12
    if first_big or second_big:
        return first_big >= second_big
    return False  # ambiguous: assume month first (US)


# ---------- Reading ----------

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _rows_from_csv(data: bytes) -> list[list[str]]:
    text = _decode(data)
    sample = text[:8192]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
    return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _rows_from_excel(data: bytes) -> list[list[str]]:
    df = pd.read_excel(io.BytesIO(data), header=None, dtype=object)
    rows = []
    for row in df.itertuples(index=False):
        cells = []
        for v in row:
            if v is None or (isinstance(v, float) and pd.isna(v)):
                cells.append("")
            elif hasattr(v, "strftime"):
                cells.append(v.strftime("%Y-%m-%d"))
            else:
                cells.append(str(v))
        rows.append(cells)
    return rows


def _find_header(rows: list[list[str]]) -> int:
    """Banks often put title rows above the table: find the header row."""
    for i, row in enumerate(rows[:30]):
        cells = [normalize_text(c) for c in row if str(c).strip()]
        if len(cells) >= 3 and any(any(k in c for k in KEYWORDS["date"]) for c in cells):
            return i
    for i, row in enumerate(rows[:30]):
        if sum(1 for c in row if str(c).strip()) >= 3:
            return i
    return 0


def read_table(filename: str, data: bytes) -> pd.DataFrame:
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        rows = _rows_from_excel(data)
    elif name.endswith((".csv", ".txt", ".tsv")):
        rows = _rows_from_csv(data)
    else:
        raise ValueError("Unsupported format. Use CSV or Excel (.xlsx).")
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if not rows:
        raise ValueError("The file is empty.")
    h = _find_header(rows)
    header = [str(c).strip() or f"column_{j + 1}" for j, c in enumerate(rows[h])]
    width = len(header)
    body = [(r + [""] * width)[:width] for r in rows[h + 1:]]
    # Repeated headers get a suffix
    seen: dict[str, int] = {}
    unique = []
    for col in header:
        seen[col] = seen.get(col, 0) + 1
        unique.append(col if seen[col] == 1 else f"{col}_{seen[col]}")
    df = pd.DataFrame(body, columns=unique, dtype=str)
    if len(df) > MAX_ROWS:
        raise ValueError(f"The file has more than {MAX_ROWS:,} rows.")
    # Lines above the header (bank name, account, period): useful to tell the currency.
    df.attrs["title_rows"] = [" ".join(str(c) for c in r if str(c).strip()) for r in rows[:h]]
    return df


# ---------- Columns ----------

def detect_mapping(columns: list[str]) -> Mapping:
    mapping = Mapping()
    used: set[str] = set()
    for role in ("date", "debit", "credit", "amount", "description"):
        for col in columns:
            norm = normalize_text(col)
            if col in used or any(x in norm for x in EXCLUDE):
                continue
            if any(k in norm for k in KEYWORDS[role]):
                setattr(mapping, role, col)
                used.add(col)
                break
    return mapping


MAPPING_TOOL = {
    "name": "map_columns",
    "description": "Says which statement column holds each field. Use null if it doesn't exist.",
    "input_schema": {
        "type": "object",
        "properties": {
            role: {"type": ["string", "null"]} for role in ("date", "description", "amount", "debit", "credit")
        },
        "required": ["date", "description", "amount", "debit", "credit"],
    },
}


def map_columns_with_llm(client: Any, model: str, df: pd.DataFrame) -> tuple[Mapping, Any]:
    sample = df.head(6).to_csv(index=False)
    response = client.messages.create(
        model=model,
        max_tokens=400,
        tools=[MAPPING_TOOL],
        tool_choice={"type": "tool", "name": "map_columns"},
        messages=[{
            "role": "user",
            "content": (
                "This is the beginning of a bank statement. Say which column is the date, which is the "
                "description and which is the amount (or debit and credit if they are separate). Use the "
                f"exact column names.\n\n{sample}"
            ),
        }],
    )
    block = next(b for b in response.content if b.type == "tool_use")
    cols = set(df.columns)
    values = {k: (v if v in cols else None) for k, v in block.input.items() if k in Mapping.__annotations__}
    return Mapping(**values), response.usage


# ---------- Normalization ----------

def normalize(df: pd.DataFrame, mapping: Mapping) -> ImportResult:
    if not mapping.complete:
        raise ValueError("Could not identify the date, description and amount columns.")
    warnings: list[str] = []
    raw_dates = df[mapping.date].astype(str).str.strip()
    iso = raw_dates.str.match(r"^\d{4}-\d{2}-\d{2}").mean() > 0.5
    day_first = False if iso else detect_day_first(raw_dates)
    dates = pd.to_datetime(raw_dates, dayfirst=day_first, format="mixed", errors="coerce")

    transactions = []
    skipped = 0
    for i in range(len(df)):
        if pd.isna(dates.iloc[i]):
            skipped += 1
            continue
        if mapping.amount:
            amount = parse_amount(df[mapping.amount].iloc[i])
        else:
            debit = parse_amount(df[mapping.debit].iloc[i]) if mapping.debit else None
            credit = parse_amount(df[mapping.credit].iloc[i]) if mapping.credit else None
            if debit is None and credit is None:
                amount = None
            else:
                amount = abs(credit or 0) - abs(debit or 0)
        if amount is None or amount == 0:
            skipped += 1
            continue
        description = re.sub(r"\s+", " ", str(df[mapping.description].iloc[i])).strip()[:200] or "(no description)"
        transactions.append({
            "date": dates.iloc[i].strftime("%Y-%m-%d"),
            "description": description,
            "amount": round(amount, 2),
            "category": None,
        })

    if not transactions:
        raise ValueError("No valid transactions found in the file.")
    if skipped:
        rows = "1 row was" if skipped == 1 else f"{skipped} rows were"
        warnings.append(f"{rows} skipped for lacking a valid date or amount (totals, balances, etc.).")
    if all(t["amount"] > 0 for t in transactions):
        warnings.append("All amounts are positive. If they are expenses, use “Flip signs”.")
    transactions.sort(key=lambda t: t["date"])
    return ImportResult(transactions=transactions, mapping=mapping, warnings=warnings)
