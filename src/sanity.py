"""Sanity checks that catch extraction errors without an external reference.

Two independent signals:

  looks_ocr_corrupted  — spots the digit corruption that OCR'd scans produce,
                         where a thousands separator is read as a decimal point
                         (``24,609`` becomes ``24.609``, a 1000x error that
                         still looks like a plausible number).

  check_arithmetic     — checks a quarter's figures against each other. A
                         filing's own numbers constrain one another, so a
                         magnitude error shows up as an impossible relation
                         (profit exceeding income, say) without needing any
                         second source.

Both are deliberately loose. They exist to catch errors of magnitude, not to
audit a filing, so a borderline case passes rather than crying wolf.
"""
from __future__ import annotations

import re

# A decimal point followed by exactly three digits. Indian financial statements
# quote values to two decimals, so ".609" in place of ",609" is the signature of
# a comma misread by OCR.
_THREE_DECIMALS = re.compile(r"[\d,]*\d\.\d{3}(?!\d)")


def looks_ocr_corrupted(text: str | None) -> list[str]:
    """Return the number-like tokens in `text` that look OCR-corrupted.

    Empty list means nothing suspicious. The tokens are returned rather than a
    bare bool so a person can judge the call themselves.
    """
    if not text:
        return []
    return [m.group(0) for m in _THREE_DECIMALS.finditer(text)]


def check_arithmetic(figures: dict[str, float | None]) -> list[str]:
    """Return a list of failed relations between one quarter's figures.

    Empty list means nothing contradicted. Every check is skipped when either
    of its inputs is missing, so a partial extraction is not penalised.
    """
    revenue = figures.get("revenue_from_operations")
    income = figures.get("total_income")
    pbt = figures.get("profit_before_tax")
    pat = figures.get("profit_after_tax")
    basic = figures.get("basic_eps")
    diluted = figures.get("diluted_eps")

    failures: list[str] = []

    # Total income includes revenue from operations plus other income, so it
    # cannot be materially smaller. 5% of slack absorbs presentation quirks.
    if revenue is not None and income is not None and income < revenue * 0.95:
        failures.append(
            f"total_income ({income:,.2f}) is below revenue_from_operations "
            f"({revenue:,.2f}); total income should include revenue"
        )

    # Profit cannot exceed the income it is earned from.
    top_line = income if income is not None else revenue
    if pat is not None and top_line is not None and pat > top_line * 1.01:
        failures.append(
            f"profit_after_tax ({pat:,.2f}) exceeds "
            f"{'total_income' if income is not None else 'revenue_from_operations'} "
            f"({top_line:,.2f})"
        )

    # A tax credit can lift PAT above PBT, but not by a multiple.
    if pat is not None and pbt is not None and pbt > 0 and pat > pbt * 2:
        failures.append(
            f"profit_after_tax ({pat:,.2f}) is more than twice "
            f"profit_before_tax ({pbt:,.2f})"
        )

    # Diluted EPS sits at or just below basic EPS; a wide gap means one of the
    # two was misread.
    if basic and diluted:
        lo, hi = sorted((abs(basic), abs(diluted)))
        if lo > 0 and hi / lo > 2:
            failures.append(
                f"basic_eps ({basic}) and diluted_eps ({diluted}) differ by "
                f"more than 2x"
            )

    # EPS should carry the sign of the profit it is derived from.
    if pat is not None and basic is not None and pat != 0 and basic != 0:
        if (pat > 0) != (basic > 0):
            failures.append(
                f"basic_eps ({basic}) and profit_after_tax ({pat:,.2f}) "
                f"disagree on sign"
            )

    return failures
