"""Indian GST maths and identifiers. All money is integer minor units."""

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh",
    "05": "Uttarakhand", "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh",
    "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur",
    "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal",
    "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra",
    "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu",
    "34": "Puducherry", "35": "Andaman and Nicobar Islands", "36": "Telangana",
    "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory",
}  # fmt: skip

_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def gstin_check_digit(first14: str) -> str:
    total = 0
    for i, ch in enumerate(first14):
        product = _CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _CHARS[(36 - total % 36) % 36]


def validate_gstin(value: str) -> str:
    value = value.strip().upper()
    if not _GSTIN.match(value) or value[:2] not in STATES:
        raise ValueError("GSTIN format is not valid")
    if gstin_check_digit(value[:14]) != value[14]:
        raise ValueError("GSTIN check digit does not match; look for a typing mistake")
    return value


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def compute(lines: list[dict], *, taxed: bool, interstate: bool) -> dict:
    """Tax per line, then sum. `taxed` is False when the seller is not GST registered."""
    out, subtotal, cgst, sgst, igst = [], 0, 0, 0, 0
    for line in lines:
        qty = Decimal(str(line["qty"]))
        discount = Decimal(str(line.get("discount_pct") or 0))
        gross = qty * Decimal(line["rate_minor"])
        taxable = _round(gross * (Decimal(100) - discount) / Decimal(100))
        rate = Decimal(str(line.get("gst_rate") or 0)) if taxed else Decimal(0)
        c = s = i = 0
        if interstate:
            i = _round(taxable * rate / 100)
        else:
            c = s = _round(taxable * rate / 200)
        subtotal, cgst, sgst, igst = subtotal + taxable, cgst + c, sgst + s, igst + i
        out.append({**line, "gst_rate": float(rate), "taxable_minor": taxable,
                    "tax_minor": c + s + i, "total_minor": taxable + c + s + i})  # fmt: skip
    return {
        "lines": out,
        "subtotal_minor": subtotal,
        "cgst_minor": cgst,
        "sgst_minor": sgst,
        "igst_minor": igst,
        "total_minor": subtotal + cgst + sgst + igst,
    }


def financial_year(day: date) -> str:
    start = day.year if day.month >= 4 else day.year - 1
    return f"{start % 100:02d}{(start + 1) % 100:02d}"


def document_number(kind: str, day: date, sequence: int) -> str:
    """Up to 16 characters, as rule 46 requires: INV/2627/00042."""
    return f"{'INV' if kind == 'invoice' else 'QTN'}/{financial_year(day)}/{sequence:05d}"
