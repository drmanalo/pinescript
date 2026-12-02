"""Python versions of the Pine built-ins the ported scripts use.

Each function takes the whole bar list and returns one value per bar, None where Pine
would give na. Shared by trendlines.py and srlevels.py.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Bar:
    high: float
    low: float
    close: float


def true_range(bars: list[Bar]) -> list[float]:
    """ta.tr(true): the first bar has no previous close, so its range is high - low."""
    out = []
    for i, b in enumerate(bars):
        if i == 0:
            out.append(b.high - b.low)
        else:
            pc = bars[i - 1].close
            out.append(max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
    return out


def sma(values: list[float], length: int) -> list[float | None]:
    """ta.sma: mean of the last `length` values, na until there are that many."""
    out: list[float | None] = [None] * len(values)
    for i in range(length - 1, len(values)):
        out[i] = sum(values[i - length + 1 : i + 1]) / length
    return out


def rma(values: list[float], length: int) -> list[float | None]:
    """ta.rma: Wilder's average, seeded with the SMA of the first `length` values."""
    out: list[float | None] = [None] * len(values)
    for i, v in enumerate(values):
        if i == length - 1:
            out[i] = sum(values[:length]) / length
        elif i >= length:
            out[i] = (out[i - 1] * (length - 1) + v) / length
    return out


def atr(bars: list[Bar], length: int) -> list[float | None]:
    """ta.atr: RMA of the true range."""
    return rma(true_range(bars), length)


def pivot_high(values: list[float], left: int, right: int) -> list[float | None]:
    """ta.pivothigh: on bar i, the value `right` bars back if it is a swing high, else na.

    The centre must be above every bar on its left and not below any bar on its right,
    so of two equal highs the first one is the pivot.
    """
    out: list[float | None] = [None] * len(values)
    for i in range(left + right, len(values)):
        c = i - right
        v = values[c]
        if all(values[c - k] < v for k in range(1, left + 1)) and all(
            values[c + k] <= v for k in range(1, right + 1)
        ):
            out[i] = v
    return out


def pivot_low(values: list[float], left: int, right: int) -> list[float | None]:
    """ta.pivotlow: mirror of pivot_high."""
    flipped = pivot_high([-v for v in values], left, right)
    return [None if v is None else -v for v in flipped]
