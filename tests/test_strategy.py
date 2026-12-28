"""Offline checks for Theta Harbor Desk's pure helpers."""

import datetime as dt
import importlib.util
import pathlib
import sys

SPEC = importlib.util.spec_from_file_location(
    "strategy",
    pathlib.Path(__file__).resolve().parents[1] / "python" / "strategy.py")
strategy = importlib.util.module_from_spec(SPEC)
sys.modules["strategy"] = strategy
SPEC.loader.exec_module(strategy)


def test_occ_symbol_encoding():
    assert strategy.occ_symbol("SPY", "270115", "call", 780) == \
        "SPY270115C00780000"
    assert strategy.occ_symbol("NVDA", "270115", "put", 132.5) == \
        "NVDA270115P00132500"


def test_deribit_symbol_encoding():
    assert strategy.deribit_symbol("BTC", 55000, "call") == \
        "BTC_USDC-29JAN27-55000-C"
    assert strategy.deribit_symbol("ETH", 1400, "put") == \
        "ETH_USDC-29JAN27-1400-P"


def test_strike_rounding_direction():
    assert strategy.round_up(761.2, 5.0) == 765.0
    assert strategy.round_down(703.9, 5.0) == 700.0


def test_deribit_qty_targets_premium():
    qty = strategy.deribit_qty(1300.0, 0.01, 0.01, 0.20)
    assert qty == 0.10
    assert strategy.deribit_qty(0.0, 0.01, 0.01, 0.20) == 0.0
    # A very cheap contract is still capped by the maximum size.
    assert strategy.deribit_qty(10.0, 0.1, 0.1, 4.0) == 4.0


def test_spread_gate_matches_venue():
    assert strategy.spread_ok(1260.0, 1280.0)
    assert not strategy.spread_ok(100.0, 130.0)
    # Ten cents or less of spread is always allowed by the venue.
    assert strategy.spread_ok(0.03, 0.09)
    assert not strategy.spread_ok(0.0, 1.0)


def test_exit_rails():
    assert strategy.exit_decision(100.0, 195.0) == "sell"
    assert strategy.exit_decision(100.0, 40.0) == "sell"
    assert strategy.exit_decision(100.0, 110.0) is None
    assert strategy.exit_decision(0.0, 110.0) is None


def test_nyse_session_window():
    monday_open = dt.datetime(2026, 12, 28, 15, 0,
                              tzinfo=dt.timezone.utc)
    monday_early = dt.datetime(2026, 12, 28, 3, 0,
                               tzinfo=dt.timezone.utc)
    new_year = dt.datetime(2027, 1, 1, 15, 0,
                           tzinfo=dt.timezone.utc)
    saturday = dt.datetime(2027, 1, 2, 15, 0,
                           tzinfo=dt.timezone.utc)
    assert strategy.nyse_open(monday_open)
    assert not strategy.nyse_open(monday_early)
    assert not strategy.nyse_open(new_year)
    assert not strategy.nyse_open(saturday)


def test_premium_spent_multipliers():
    positions = [
        {"symbol": "SPY270115C00780000", "qty": "1", "avg_cost": "2.0"},
        {"symbol": "BTC_USDC-29JAN27-55000-C", "qty": "0.1",
         "avg_cost": "1280"},
    ]
    assert strategy.premium_spent(positions) == 200.0 + 128.0


if __name__ == "__main__":
    test_occ_symbol_encoding()
    test_deribit_symbol_encoding()
    test_strike_rounding_direction()
    test_deribit_qty_targets_premium()
    test_spread_gate_matches_venue()
    test_exit_rails()
    test_nyse_session_window()
    test_premium_spent_multipliers()
    print("ok")
