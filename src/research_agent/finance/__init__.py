"""Personal finance assistant."""

from .agent import FinanceAgent
from .categorize import CATEGORIES, categorize
from .currency import CURRENCIES, detect_currency
from .parsing import detect_mapping, map_columns_with_llm, normalize, parse_amount, read_table

__all__ = [
    "CATEGORIES",
    "CURRENCIES",
    "FinanceAgent",
    "categorize",
    "detect_currency",
    "detect_mapping",
    "map_columns_with_llm",
    "normalize",
    "parse_amount",
    "read_table",
]
