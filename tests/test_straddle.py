"""Unit tests for straddle.py, the Python port of straddle.pine, on hand-made hourly bars.

Bars start Monday 30 Nov 2026 20:00 London (UTC in winter), one per hour, flat at the previous
close unless a test changes them. ATR is fixed at 1, so the buffer is 0.05.

    index  0  1 | 2  3  4  5  6  7  8  9 | 10 11 ... 15 | 16 ... 25 | 26
    hour  20 21 |22 23 00 01 02 03 04 05 | 06 07 ... 11 | 12 ... 21 | 22
                 overnight range           orders live   after cutoff  closed

The range is high 101 (set at 23:00) and low 99 (set at 03:00, after midnight).
"""

from datetime import datetime, timezone

import pytest

from straddle import Candle, Settings, run

T0 = int(datetime(2026, 11, 30, 20, tzinfo=timezone.utc).timestamp() * 1000)
HOUR = 3_600_000
N = 30

PLACE, OPEN_0600, OPEN_0700, OPEN_0800, NOON, EOD_BAR = 9, 10, 11, 12, 16, 26


def bars(changes: dict[int, tuple[float, float, float, float]] | None = None) -> list[Candle]:
    """Hourly candles, flat at the previous close except for the given (open, high, low, close)."""
    changes = {3: (100, 101, 100, 100), 7: (100, 100, 99, 100), 0: (100, 110, 90, 100)} | (changes or {})
    out, last = [], 100.0
    for i in range(N):
        o, h, l, c = changes.get(i, (last, last, last, last))
        out.append(Candle(T0 + i * HOUR, o, h, l, c))
        last = c
    return out


def go(changes=None, **kw):
    return run(bars(changes), 60, Settings(**kw), fixed_atr=1.0)


# ─── Levels ───────────────────────────────────────────────────────────────────

def test_range_spans_midnight_and_ignores_bars_outside_it():
    lv = go().levels
    assert len(lv) == 1
    assert lv[0].bar == PLACE                 # placed on the 05:00 bar's close, live from 06:00
    assert (lv[0].range_hi, lv[0].range_lo) == (101, 99)  # bar 0 at 20:00 is outside


def test_entries_sit_an_atr_buffer_outside_the_range_with_one_to_one_targets():
    lv = go().levels[0]
    assert lv.long_entry == pytest.approx(101.05)
    assert lv.long_sl == pytest.approx(98.95)
    assert lv.long_tp == pytest.approx(103.15)
    assert lv.short_entry == pytest.approx(98.95)
    assert lv.short_sl == pytest.approx(101.05)
    assert lv.short_tp == pytest.approx(96.85)


def test_risk_reward_scales_the_target():
    lv = go(rr=2.0).levels[0]
    assert lv.long_tp == pytest.approx(101.05 + 2 * 2.1)
    assert lv.short_tp == pytest.approx(98.95 - 2 * 2.1)


def test_midpoint_stop_loss():
    lv = go(sl_mode="Range midpoint").levels[0]
    assert lv.long_sl == lv.short_sl == 100
    assert lv.long_tp == pytest.approx(102.10)
    assert lv.short_tp == pytest.approx(97.90)


def test_buffer_scales_with_atr():
    lv = run(bars(), 60, Settings(), fixed_atr=4.0).levels[0]
    assert lv.long_entry == pytest.approx(101.2)
    assert lv.short_entry == pytest.approx(98.8)


# ─── Fills ────────────────────────────────────────────────────────────────────

def test_nothing_fills_before_six():
    # the range bars themselves never trigger orders: they are not placed yet
    assert go().trades == []


def test_breakout_up_hits_target():
    t = go({OPEN_0700: (100, 103.2, 100, 103)}).trades
    assert len(t) == 1
    assert (t[0].side, t[0].entry_bar, t[0].entry_price) == (1, OPEN_0700, pytest.approx(101.05))
    assert (t[0].exit_price, t[0].reason) == (pytest.approx(103.15), "TP")


def test_breakout_down_hits_target():
    t = go({OPEN_0700: (100, 100, 96.5, 97)}).trades
    assert len(t) == 1
    assert (t[0].side, t[0].entry_price) == (-1, pytest.approx(98.95))
    assert (t[0].exit_price, t[0].reason) == (pytest.approx(96.85), "TP")


def test_gap_through_entry_fills_at_open():
    t = go({OPEN_0600: (101.5, 101.6, 101.4, 101.5)}).trades
    assert t[0].entry_price == 101.5


FAKE_OUT = {OPEN_0700: (100, 101.5, 100, 101.2), OPEN_0800: (101.2, 101.2, 98.0, 98.5)}


def test_without_oco_a_stopped_long_reverses_into_the_short():
    t = go(FAKE_OUT).trades
    assert [(x.side, x.reason) for x in t] == [(1, "SL"), (-1, "EOD")]
    assert t[0].exit_price == t[1].entry_price == pytest.approx(98.95)


def test_with_oco_the_first_fill_cancels_the_other_side():
    t = go(FAKE_OUT, oco=True).trades
    assert [(x.side, x.reason) for x in t] == [(1, "SL")]


# ─── Cutoff and daily close ──────────────────────────────────────────────────

def test_unfilled_orders_are_cancelled_at_cutoff():
    assert go({NOON: (100, 102, 100, 101.5)}).trades == []


def test_without_cutoff_orders_stay_live_after_noon():
    t = go({NOON: (100, 102, 100, 101.5)}, use_cut=False).trades
    assert t[0].entry_bar == NOON


def test_open_trade_is_closed_at_the_next_open_after_the_daily_close():
    t = go({OPEN_0700: (100, 101.5, 100, 101.2)}).trades
    assert [(x.side, x.reason) for x in t] == [(1, "EOD")]
    assert (t[0].exit_bar, t[0].exit_price) == (EOD_BAR, 101.2)


def test_without_daily_close_the_trade_stays_open():
    t = go({OPEN_0700: (100, 101.5, 100, 101.2)}, use_close=False).trades
    assert t[0].exit_bar is None


# ─── Range resets ─────────────────────────────────────────────────────────────

def test_weekend_gap_starts_a_new_range():
    # Friday 22:00-23:00, then nothing until Sunday 22:00: the Friday bars must not count
    fri = int(datetime(2026, 12, 4, 22, tzinfo=timezone.utc).timestamp() * 1000)
    sun = int(datetime(2026, 12, 6, 22, tzinfo=timezone.utc).timestamp() * 1000)
    cs = [Candle(fri, 100, 105, 95, 100), Candle(fri + HOUR, 100, 100, 100, 100)]
    cs += [Candle(sun + k * HOUR, 100, 100.5, 99.5, 100) for k in range(10)]
    lv = run(cs, 60, Settings(), fixed_atr=1.0).levels
    assert [(x.range_hi, x.range_lo) for x in lv] == [(100.5, 99.5)]
