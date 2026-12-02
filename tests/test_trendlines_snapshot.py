"""Compare trendlines.pine as TradingView drew it with the Python reference.

The snapshots in tests/data/trendlines_*.json are read off a live chart. Each holds:
  bars    [time, high, low, close] for the history loaded on the chart
  labels  the script's HH/HL/LL/LH labels in creation order (id), with prices
  lines   the script's trendlines in creation order, with start/end prices, width, direction

TradingView gives drawing positions as an index into its own point table, not a bar index, so
the test compares order and prices instead: TradingView ran the script over more history
than the chart had loaded, and after a warm-up the reference must reproduce the last
labels and lines exactly, in the same order.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from trendlines import Bar, run

DATA = Path(__file__).parent / "data"
SNAPS = sorted(DATA.glob("trendlines_*.json"))
PRICE_TOL = 1e-6


def same(a: float, b: float) -> bool:
    return abs(a - b) <= PRICE_TOL * max(1.0, abs(a))


def eq(t: tuple, p: tuple) -> bool:
    """Same item: text fields equal, prices within tolerance."""
    return len(t) == len(p) and all(
        same(x, y) if isinstance(x, float) else x == y for x, y in zip(t, p)
    )


def matches_tail(tv: list[tuple], py: list[tuple]) -> bool:
    """The reference's items must be exactly the last items TradingView drew."""
    return len(py) <= len(tv) and all(eq(t, p) for t, p in zip(tv[-len(py):], py))


def first_diff(tv: list[tuple], py: list[tuple]) -> str:
    if len(py) > len(tv):
        return f"Python has {len(py)} items, TradingView only {len(tv)}"
    tail = tv[-len(py):]
    k = next(k for k, (t, p) in enumerate(zip(tail, py)) if not eq(t, p))
    return (f"first difference at item {k} of the last {len(py)}:\n"
            f"  TradingView {tail[max(0, k - 2):k + 3]}\n  Python      {py[max(0, k - 2):k + 3]}")


@pytest.mark.skipif(not SNAPS, reason="no TradingView snapshots in tests/data")
@pytest.mark.parametrize("path", SNAPS, ids=[p.name for p in SNAPS])
def test_matches_tradingview_snapshot(path: Path):
    snap = json.loads(path.read_text())
    bars = [Bar(h, l, c) for _t, h, l, c in snap["bars"]]
    warmup = min(300, len(bars) // 5)
    ref = run(bars)

    tv_labels = [(lb["text"], float(lb["price"])) for lb in sorted(snap["labels"], key=lambda x: x["id"])]
    py_labels = [(e.kind, float(e.price)) for e in ref.events if e.confirm >= warmup]
    assert len(py_labels) >= 10, "too few labels after warm-up to mean anything"
    assert matches_tail(tv_labels, py_labels), "labels differ, " + first_diff(tv_labels, py_labels)

    tv_lines = [
        ("up" if ln["dir"] == "up" else "down", float(ln["y1"]), float(ln["y2"]), ln["width"])
        for ln in sorted(snap["lines"], key=lambda x: x["id"])
    ]
    start = next((k for k, ln in enumerate(ref.lines) if ln.x1 >= warmup), len(ref.lines))
    py_lines = [("up" if ln.up else "down", float(ln.y1), float(ln.y2), ln.width) for ln in ref.lines[start:]]
    assert matches_tail(tv_lines, py_lines), "lines differ, " + first_diff(tv_lines, py_lines)
