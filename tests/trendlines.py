"""Python port of trendlines.pine.

Mirrors the Pine script bar by bar, in the same order of operations, so its output can be
compared with what TradingView produces. Keep it in step with the Pine code: when the
script changes, change this file the same way.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

from pine import Bar, atr as atr_series


@dataclass
class Swing:
    price: float
    bar: int


@dataclass
class Pending:
    swing: Swing
    ref: float


@dataclass
class Line:
    x1: int
    y1: float
    x2: int
    y2: float
    width: int = 2
    up: bool = True
    kind: str = "trend"  # "trend" or "channel"
    created: int = field(default_factory=itertools.count().__next__)  # creation order

    def price_at(self, x: int) -> float:
        # line.get_price: straight line through both points, extended either way
        return self.y1 + (self.y2 - self.y1) / (self.x2 - self.x1) * (x - self.x1)


@dataclass
class Trend:
    up: bool
    points: list[Swing] = field(default_factory=list)
    line: Line | None = None
    channel: Line | None = None  # parallel to `line`, `off` away on the other side of price
    off: float | None = None
    touches: int = 0
    drawn: list[Line] = field(default_factory=list)  # every line object, in creation order

    def stop(self, i: int) -> None:
        # end the line and its channel at bar i, where they were when they stopped extending
        if self.line is not None:
            self.line.x2, self.line.y2 = i, self.line.price_at(i)
            self.line = None
        if self.channel is not None:
            self.channel.x2, self.channel.y2 = i, self.channel.price_at(i)
            self.channel = None
        self.off = None

    def reset(self, s: Swing, i: int) -> None:
        self.stop(i)
        self.points = [s]

    def refit(self, tol: float, min_touches: int, bars: list[Bar], i: int) -> None:
        n = len(self.points)
        if n < 2:
            return
        last = self.points[-1]
        best_j, best_t = -1, 0
        for j in range(n - 1):
            a = self.points[j]
            slope = (last.price - a.price) / (last.bar - a.bar)
            count, ok = 0, True
            for p in self.points[j:]:
                d = p.price - (a.price + slope * (p.bar - a.bar))
                if abs(d) <= tol:
                    count += 1
                elif (d < 0) if self.up else (d > 0):
                    ok = False
            if ok and count > best_t:
                best_t, best_j = count, j
        if best_t >= min_touches:
            a = self.points[best_j]
            if self.line is None:          # Pine creates the line once, then moves its points
                self.line = Line(a.bar, a.price, last.bar, last.price, up=self.up)
                self.drawn.append(self.line)
            self.line.x1, self.line.y1, self.line.x2, self.line.y2 = a.bar, a.price, last.bar, last.price
            self.line.width = 3 if best_t > min_touches else 2
            self.touches = best_t
            # measure the channel again: the farthest any earlier bar since the start went
            # beyond the line on the far side (the current bar is added by update_channel)
            slope = (last.price - a.price) / (last.bar - a.bar)
            off = 0.0
            for k in range(1, min(i - a.bar, 4999) + 1):
                v = a.price + slope * (i - k - a.bar)
                b = bars[i - k]
                off = max(off, b.high - v if self.up else v - b.low)
            self.off = off

    def update_channel(self, i: int, b: Bar) -> None:
        """Keep the channel parallel to the line, just beyond the farthest price so far."""
        if self.line is None:
            return
        v = self.line.price_at(i)
        self.off = max(self.off or 0.0, b.high - v if self.up else v - b.low)
        o = self.off if self.up else -self.off
        ln = self.line
        if self.channel is None:
            self.channel = Line(ln.x1, ln.y1 + o, ln.x2, ln.y2 + o, width=1, up=self.up, kind="channel")
            self.drawn.append(self.channel)
        self.channel.x1, self.channel.y1 = ln.x1, ln.y1 + o
        self.channel.x2, self.channel.y2 = ln.x2, ln.y2 + o

    def check_break(self, i: int, close: float) -> None:
        if self.line is not None:
            v = self.line.price_at(i)
            if (close < v) if self.up else (close > v):
                self.stop(i)
                self.points = []


@dataclass(frozen=True)
class Event:
    """A labelled swing. `confirm` is the bar the label is decided on, `bar` where it is drawn."""

    kind: str  # "HH", "HL", "LL" or "LH"
    confirm: int
    bar: int
    price: float


@dataclass
class Result:
    events: list[Event]
    up_line: list[float | None]  # value of the active uptrend line at each bar's close
    dn_line: list[float | None]
    lines: list[Line]  # every trendline and channel drawn, in creation order, with final points


def run(
    bars: list[Bar],
    rev_mult: float = 3.0,
    atr_len: int = 14,
    min_touches: int = 3,
    tolerance: float = 0.5,
    fixed_atr: float | None = None,
    show_channel: bool = True,
) -> Result:
    """Run the script's logic over `bars`. `fixed_atr` replaces ta.atr for hand-made tests."""
    atr = [fixed_atr] * len(bars) if fixed_atr is not None else atr_series(bars, atr_len)

    direction = 1
    leg: Swing | None = None
    last_h: Swing | None = None
    last_l: Swing | None = None
    pending_low: Pending | None = None
    pending_high: Pending | None = None
    uptrend, downtrend = Trend(True), Trend(False)

    events: list[Event] = []
    up_line: list[float | None] = []
    dn_line: list[float | None] = []

    for i, b in enumerate(bars):
        a = atr[i]
        min_dist = None if a is None else a * rev_mult

        if leg is None:
            leg = Swing(b.high, i)

        uptrend.check_break(i, b.close)
        downtrend.check_break(i, b.close)

        if min_dist is not None and not math.isnan(min_dist):
            if direction == 1:
                if b.high > leg.price:
                    leg = Swing(b.high, i)
                elif b.low <= leg.price - min_dist:
                    sw = leg
                    if last_h is not None:
                        if sw.price > last_h.price:
                            events.append(Event("HH", i, sw.bar, sw.price))
                        elif sw.price < last_h.price and last_l is not None:
                            pending_high = Pending(sw, last_l.price)
                    if last_h is None or sw.price >= last_h.price or not downtrend.points:
                        downtrend.reset(sw, i)
                    last_h = sw
                    direction = -1
                    leg = Swing(b.low, i)
            else:
                if b.low < leg.price:
                    leg = Swing(b.low, i)
                elif b.high >= leg.price + min_dist:
                    sw = leg
                    if last_l is not None:
                        if sw.price < last_l.price:
                            events.append(Event("LL", i, sw.bar, sw.price))
                        elif sw.price > last_l.price and last_h is not None:
                            pending_low = Pending(sw, last_h.price)
                    if last_l is None or sw.price <= last_l.price or not uptrend.points:
                        uptrend.reset(sw, i)
                    last_l = sw
                    direction = 1
                    leg = Swing(b.high, i)

        if pending_low is not None:
            if b.low < pending_low.swing.price:
                pending_low = None
            elif b.high > pending_low.ref:
                events.append(Event("HL", i, pending_low.swing.bar, pending_low.swing.price))
                if not uptrend.points or uptrend.points[-1].bar != pending_low.swing.bar:
                    uptrend.points.append(pending_low.swing)
                    uptrend.refit(a * tolerance, min_touches, bars, i)
                pending_low = None

        if pending_high is not None:
            if b.high > pending_high.swing.price:
                pending_high = None
            elif b.low < pending_high.ref:
                events.append(Event("LH", i, pending_high.swing.bar, pending_high.swing.price))
                if not downtrend.points or downtrend.points[-1].bar != pending_high.swing.bar:
                    downtrend.points.append(pending_high.swing)
                    downtrend.refit(a * tolerance, min_touches, bars, i)
                pending_high = None

        if show_channel:
            uptrend.update_channel(i, b)
            downtrend.update_channel(i, b)

        up_line.append(uptrend.line.price_at(i) if uptrend.line else None)
        dn_line.append(downtrend.line.price_at(i) if downtrend.line else None)

    lines = sorted(uptrend.drawn + downtrend.drawn, key=lambda ln: ln.created)
    return Result(events, up_line, dn_line, lines)
