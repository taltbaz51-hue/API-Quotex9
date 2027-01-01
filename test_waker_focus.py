"""Regression tests for Waker's three-completed-candle focus rotation."""
from main import _advance_waker_focus


def test_missing_market_data_does_not_increment_or_rotate():
    ts, missed, rotate = _advance_waker_focus(None, 1_000, 2, 60)
    assert (ts, missed, rotate) == (1_000, 2, False)


def test_first_candle_establishes_baseline_without_counting():
    ts, missed, rotate = _advance_waker_focus({"candle_ts": 1_060}, None, 0, 60)
    assert (ts, missed, rotate) == (1_060.0, 0, False)


def test_same_candle_does_not_increment():
    ts, missed, rotate = _advance_waker_focus({"candle_ts": 1_060}, 1_060, 1, 60)
    assert (ts, missed, rotate) == (1_060, 1, False)


def test_new_closed_candle_increments_once():
    ts, missed, rotate = _advance_waker_focus({"candle_ts": 1_120}, 1_060, 1, 60)
    assert (ts, missed, rotate) == (1_120.0, 2, False)


def test_rotation_only_after_three_completed_candles():
    ts, missed, rotate = _advance_waker_focus({"candle_ts": 1_180}, 1_060, 1, 60)
    assert (ts, missed, rotate) == (1_180.0, 3, True)


def test_waker_uses_one_acceptance_floor_of_69_percent():
    from waker_engine import WAKER_CONFIG
    assert WAKER_CONFIG['minScore'] == 69
    assert WAKER_CONFIG['minPassedChecks'] == 0
