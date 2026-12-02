"""Compare trendlines.pine as TradingView ran it with the Python reference, bar by bar.

Exporting data from TradingView:
  1. Add trendlines.pine to a chart with its default settings.
  2. Layout menu (arrow next to the layout name) > Export chart data..., pick the chart,
     time format ISO or UNIX, then export.
  3. Save the CSV into tests/data/ as trendlines_<symbol>_<timeframe>.csv. Each one is a test case.

The export holds the bars plus the script's hidden t_* plots (swing labels and line values),
so the test checks what TradingView actually computed, not a copy of the logic.

The first bars are skipped: the export may start later than the history the script ran on,
so the swing state needs a few swings to line up.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import pytest

from trendlines import Bar, Event, run

DATA = Path(__file__).parent / "data"
CSVS = sorted(DATA.glob("trendlines_*.csv"))
KINDS = ("HH", "HL", "LL", "LH")
PRICE_TOLERANCE = 2e-5   # plots are exported rounded to the symbol's tick size


def num(s: str | None) -> float | None:
    if s is None or s.strip() in ("", "NaN", "nan"):
        return None
    v = float(s)
    return None if math.isnan(v) else v


def load(path: Path) -> tuple[list[Bar], list[dict[str, str]]]:
    with path.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        pytest.fail(f"{path.name} is empty")
    missing = [c for c in ("high", "low", "close", "t_HH", "t_up_line") if c not in rows[0]]
    if missing:
        pytest.fail(
            f"{path.name} lacks columns {missing}. Export with trendlines.pine on the chart; "
            f"found {list(rows[0])}"
        )
    bars = [Bar(float(r["high"]), float(r["low"]), float(r["close"])) for r in rows]
    return bars, rows


def pine_events(rows: list[dict[str, str]]) -> list[Event]:
    out = []
    for i, r in enumerate(rows):
        for k in KINDS:
            price = num(r[f"t_{k}"])
            if price is not None:
                out.append(Event(k, i, i - int(num(r[f"t_{k}_back"])), price))
    return out


def key(e: Event) -> tuple[str, int, int, int]:
    return (e.kind, e.confirm, e.bar, round(e.price / PRICE_TOLERANCE))


@pytest.mark.skipif(not CSVS, reason="no chart exports in tests/data (see module docstring)")
@pytest.mark.parametrize("path", CSVS, ids=[p.name for p in CSVS])
def test_matches_tradingview(path: Path):
    bars, rows = load(path)
    warmup = min(300, len(bars) // 5)
    ref = run(bars)

    tv = {key(e) for e in pine_events(rows) if e.confirm >= warmup}
    py = {key(e) for e in ref.events if e.confirm >= warmup}
    assert tv, "no swing events after warm-up; is the export long enough?"
    only_tv, only_py = sorted(tv - py, key=lambda k: k[1]), sorted(py - tv, key=lambda k: k[1])
    assert not only_tv and not only_py, (
        f"labels differ.\n  TradingView only: {only_tv[:10]}\n  Python only:      {only_py[:10]}"
    )

    for name, col, series in (("uptrend", "t_up_line", ref.up_line), ("downtrend", "t_dn_line", ref.dn_line)):
        bad = []
        for i in range(warmup, len(bars)):
            tv_v, py_v = num(rows[i][col]), series[i]
            same = (tv_v is None and py_v is None) or (
                tv_v is not None and py_v is not None and abs(tv_v - py_v) <= PRICE_TOLERANCE
            )
            if not same:
                bad.append((i, tv_v, py_v))
        assert not bad, f"{name} line differs at (bar, TradingView, Python): {bad[:10]}"
