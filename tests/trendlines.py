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
    created: int = field(default_factory=itertools.count().__next__)  # creation order

    def price_at(self, x: int) -> float:
        # line.get_price: straight line through both points, extended either way
        return self.y1 + (self.y2 - self.y1) / (self.x2 - self.x1) * (x - self.x1)


@dataclass
class Trend:
    up: bool
    points: list[Swing] = field(default_factory=list)
    line: Line | None = None
    touches: int = 0
    drawn: list[Line] = field(default_factory=list)  # every line object, in creation order

    def stop(self, i: int) -> None:
        # end the line at bar i, where it was when it stopped extending
        if self.line is not None:
            self.line.x2, self.line.y2 = i, self.line.price_at(i)
            self.line = None

    def reset(self, s: Swing, i: int) -> None:
        self.stop(i)
        self.points = [s]

    def refit(self, tol: float, min_touches: int) -> None:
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
    lines: list[Line]  # every trendline drawn, in creation order, with its final points


def run(
    bars: list[Bar],
    rev_mult: float = 3.0,
    atr_len: int = 14,
    min_touches: int = 3,
    tolerance: float = 0.5,
    fixed_atr: float | None = None,
) -> Result:
    """Run the script's logic over `bars`. `fixed_atr` replaces ta.atr for hand-made tests."""
    atr = [fixed_atr] * len(bars) if fixed_atr is not None else atr_series(bars, atr_len)

    direction = 1
    leg: Swing | None = None
    last_h: Swing | None = None
    last_l: Swing | None = None
    pend_l: Pending | None = None
    pend_h: Pending | None = None
    up_t, dn_t = Trend(True), Trend(False)

    events: list[Event] = []
    up_line: list[float | None] = []
    dn_line: list[float | None] = []

    for i, b in enumerate(bars):
        a = atr[i]
        min_dist = None if a is None else a * rev_mult

        if leg is None:
            leg = Swing(b.high, i)

        up_t.check_break(i, b.close)
        dn_t.check_break(i, b.close)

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
                            pend_h = Pending(sw, last_l.price)
                    if last_h is None or sw.price >= last_h.price or not dn_t.points:
                        dn_t.reset(sw, i)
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
                            pend_l = Pending(sw, last_h.price)
                    if last_l is None or sw.price <= last_l.price or not up_t.points:
                        up_t.reset(sw, i)
                    last_l = sw
                    direction = 1
                    leg = Swing(b.high, i)

        if pend_l is not None:
            if b.low < pend_l.swing.price:
                pend_l = None
            elif b.high > pend_l.ref:
                events.append(Event("HL", i, pend_l.swing.bar, pend_l.swing.price))
                if not up_t.points or up_t.points[-1].bar != pend_l.swing.bar:
                    up_t.points.append(pend_l.swing)
                    up_t.refit(a * tolerance, min_touches)
                pend_l = None

        if pend_h is not None:
            if b.high > pend_h.swing.price:
                pend_h = None
            elif b.low < pend_h.ref:
                events.append(Event("LH", i, pend_h.swing.bar, pend_h.swing.price))
                if not dn_t.points or dn_t.points[-1].bar != pend_h.swing.bar:
                    dn_t.points.append(pend_h.swing)
                    dn_t.refit(a * tolerance, min_touches)
                pend_h = None

        up_line.append(up_t.line.price_at(i) if up_t.line else None)
        dn_line.append(dn_t.line.price_at(i) if dn_t.line else None)

    lines = sorted(up_t.drawn + dn_t.drawn, key=lambda ln: ln.created)
    return Result(events, up_line, dn_line, lines)
