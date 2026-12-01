"""Sanity-check tests.

The OCR cases use real corruption observed in Vedanta's Q1FY27 filing, whose
results pages are 600-ppi scans with an OCR text layer:

    23,731 +    878  =  24,609   read as  24.609
    78,437 - 76,672  =   1,765   read as   1.765

A comma taken for a decimal point is a 1000x error that still looks like a
plausible figure, which is exactly why it has to be caught mechanically.
"""
from __future__ import annotations

import pytest

from src.sanity import check_arithmetic, looks_ocr_corrupted


# ---------- OCR digit corruption ----------


@pytest.mark.parametrize("text", ["24.609", "1.765", "Total income 24.609"])
def test_flags_real_ocr_corruption(text):
    assert looks_ocr_corrupted(text)


@pytest.mark.parametrize(
    "text",
    [
        "1,34,932.00",  # Indian grouping, two decimals - correct
        "24,609",  # correct separator
        "Revenue 48,211.50 crore",
        "(526.00)",  # negative in parentheses
        "",
        None,
    ],
)
def test_does_not_flag_well_formed_numbers(text):
    assert looks_ocr_corrupted(text) == []


def test_returns_the_offending_tokens():
    """The caller gets the tokens, not a bare bool, so a person can judge."""
    found = looks_ocr_corrupted("revenue 24.609 and profit 1.765 reported")
    assert found == ["24.609", "1.765"]


def test_four_decimals_is_not_the_ocr_signature():
    """Only three digits after the point matches a misread thousands group."""
    assert looks_ocr_corrupted("ratio 1.2345") == []


# ---------- arithmetic ----------


def test_clean_figures_raise_nothing():
    assert (
        check_arithmetic(
            {
                "revenue_from_operations": 23731.0,
                "total_income": 24609.0,
                "profit_before_tax": 8000.0,
                "profit_after_tax": 5294.0,
                "basic_eps": 13.52,
                "diluted_eps": 13.48,
            }
        )
        == []
    )


def test_catches_the_thousandfold_ocr_error():
    """The Vedanta case: revenue corrupted to 24.609 while profit stays real.

    This is the failure the whole check exists for - the number looks
    plausible on its own and only contradicts its neighbours.
    """
    failures = check_arithmetic(
        {
            "revenue_from_operations": 23731.0,
            "total_income": 24.609,  # OCR corruption
            "profit_after_tax": 5294.0,
        }
    )
    assert failures
    assert any("total_income" in f for f in failures)


def test_profit_cannot_exceed_income():
    failures = check_arithmetic(
        {"total_income": 1.765, "profit_after_tax": 1765.0}
    )
    assert any("exceeds" in f for f in failures)


def test_pat_far_above_pbt_is_flagged():
    failures = check_arithmetic(
        {"profit_before_tax": 100.0, "profit_after_tax": 5000.0}
    )
    assert any("twice" in f for f in failures)


def test_small_tax_credit_is_not_flagged():
    """PAT above PBT is legitimate with a tax credit; only a multiple is odd."""
    assert (
        check_arithmetic({"profit_before_tax": 100.0, "profit_after_tax": 115.0})
        == []
    )


def test_eps_pair_wildly_apart_is_flagged():
    failures = check_arithmetic({"basic_eps": 21.01, "diluted_eps": 2.101})
    assert any("2x" in f for f in failures)


def test_normal_eps_pair_passes():
    assert check_arithmetic({"basic_eps": 21.01, "diluted_eps": 20.98}) == []


def test_eps_sign_disagreeing_with_profit_is_flagged():
    failures = check_arithmetic({"profit_after_tax": 5294.0, "basic_eps": -13.52})
    assert any("sign" in f for f in failures)


def test_loss_making_quarter_is_not_flagged():
    """Negative profit with negative EPS is consistent, not an error."""
    assert (
        check_arithmetic({"profit_after_tax": -500.0, "basic_eps": -1.28}) == []
    )


def test_missing_inputs_skip_their_checks():
    """A partial extraction must not be penalised for what it lacks."""
    assert check_arithmetic({}) == []
    assert check_arithmetic({"revenue_from_operations": 100.0}) == []
    assert check_arithmetic({"profit_after_tax": None, "total_income": 5.0}) == []
