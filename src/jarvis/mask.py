"""Mask sensitive numbers before text leaves the Mac (MCP tool results).

Masked always: USCIS receipt numbers, A-numbers, SSNs, card and account numbers,
email addresses. Masked unless [mcp] show_amounts = true: money amounts.
Percentages, dates, tickers and share counts are left alone.
"""
from __future__ import annotations

import re

RULES = [
    # USCIS receipts: 3 letters + 10 digits (IOE1234567890, MSC..., EAC...)
    (re.compile(r"\b([A-Z]{3})\d{7}(\d{3})\b"), r"\1•••••••\2"),
    # A-numbers: A + 8 or 9 digits
    (re.compile(r"\bA-?\d{3}-?\d{3}-?\d{2,3}\b"), "A•••••••••"),
    # SSN
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "•••-••-••••"),
    # Card / account numbers: 8+ digits, optionally grouped; keep the last 4
    (re.compile(r"\b(?:\d[ -]?){4,}(\d{4})\b"), r"••••\1"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "•••@•••"),
]
MONEY = re.compile(r"(?<![\w.])(?:[A-Z]{2,3}\s?)?[$€£¥]\s?-?\d[\d,]*(?:\.\d+)?(?:\s?[kKmM]\b)?")


def mask(text: str, show_amounts: bool = False) -> str:
    for pattern, repl in RULES:
        text = pattern.sub(repl, text)
    if not show_amounts:
        text = MONEY.sub("$•••", text)
    return text
