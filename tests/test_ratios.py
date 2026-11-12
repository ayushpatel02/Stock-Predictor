"""Pure-function tests for src/ratios.py. No LLM, no I/O."""
from src.ratios import (
    _prev_quarter,
    _year_ago_quarter,
    debt_to_equity,
    eps,
    growth,
    operating_margin,
    pe,
    roce,
    roe,
)


def test_growth_normal():
    assert growth(110, 100) == 0.1


def test_growth_negative():
    assert growth(90, 100) == -0.1


def test_growth_zero_previous_returns_none():
    assert growth(50, 0) is None


def test_growth_none_inputs_return_none():
    assert growth(None, 100) is None
    assert growth(100, None) is None


def test_operating_margin():
    assert operating_margin(20, 100) == 0.2
    assert operating_margin(20, 0) is None
    assert operating_margin(None, 100) is None


def test_roe():
    assert roe(50, 500) == 0.1
    assert roe(50, 0) is None


def test_roce_combines_equity_and_debt():
    assert roce(100, 400, 600) == 0.1


def test_roce_zero_denom():
    assert roce(100, 0, 0) is None


def test_debt_to_equity():
    assert debt_to_equity(50, 100) == 0.5
    assert debt_to_equity(50, 0) is None


def test_eps_fn():
    assert eps(1000, 100) == 10.0


def test_pe_fn():
    assert pe(100, 10) == 10.0
    assert pe(100, 0) is None


def test_prev_quarter_wraps_fy():
    assert _prev_quarter("Q1FY27") == "Q4FY26"
    assert _prev_quarter("Q2FY27") == "Q1FY27"


def test_year_ago_quarter():
    assert _year_ago_quarter("Q2FY27") == "Q2FY26"
    assert _year_ago_quarter("Q1FY27") == "Q1FY26"
