"""Python port of straddle.pine, including the part of TradingView's broker emulator it relies on.

Mirrors the Pine script bar by bar, in the same order of operations. Keep it in step with
the Pine code: when the script changes, change this file the same way.

Broker emulator rules used here (TradingView defaults, no bar magnifier):
- Orders placed on a bar's close are live from the next bar.
- Market orders (strategy.close_all) fill at the next bar's open.
- Inside a bar price moves open -> high -> low -> close if the open is nearer the high,
  else open -> low -> high -> close. Orders fill in the order price reaches them.
- A stop or limit that the open has already gone past fills at the open.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from pine import Bar, atr as atr_series

MINUTE = 60_000
GAP = 12 * 60 * MINUTE


@dataclass
class Candle:
    time: int  # bar open, epoch milliseconds
    open: float
    high: float
    low: float
    close: float


@dataclass
class Settings:
    session: str = "2200-0600"
    timezone: str = "Europe/London"
    atr_len: int = 14
    atr_buf: float = 0.05
    rr: float = 1.0
    sl_mode: str = "Behind range"  # or "Range midpoint"
    oco: bool = False
    use_close: bool = True
    close_h: int = 22
    close_m: int = 0
    use_cut: bool = True
    cut_h: int = 12
    cut_m: int = 0


@dataclass
class Levels:
    bar: int  # bar whose close placed the orders
    range_hi: float
    range_lo: float
    long_entry: float
    long_sl: float
    long_tp: float
    short_entry: float
    short_sl: float
    short_tp: float


@dataclass
class Trade:
    side: int  # 1 long, -1 short
    entry_bar: int
    entry_price: float
    exit_bar: int | None = None
    exit_price: float | None = None
    reason: str = ""  # "SL", "TP", "EOD" or "reverse"


@dataclass
class Result:
    levels: list[Levels] = field(default_factory=list)
    trades: list[Trade] = field(default_factory=list)


def hhmm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[2:4])


def run(candles: list[Candle], tf_minutes: int, s: Settings = Settings(),
        fixed_atr: float | None = None) -> Result:
    zone = ZoneInfo(s.timezone)
    tf_ms = tf_minutes * MINUTE
    start_min, end_min = hhmm(s.session[:4]), hhmm(s.session[5:9])

    def minute_of_day(t: int) -> int:
        d = datetime.fromtimestamp(t / 1000, timezone.utc).astimezone(zone)
        return d.hour * 60 + d.minute

    def in_session(m: int) -> bool:
        if start_min > end_min:
            return m >= start_min or m < end_min
        return start_min <= m < end_min

    def since_end(h: int, m: int) -> int:
        return (h * 60 + m - end_min + 1440) % 1440

    cut_after, close_after = since_end(s.cut_h, s.cut_m), since_end(s.close_h, s.close_m)

    if fixed_atr is None:
        atrs = atr_series([Bar(c.high, c.low, c.close) for c in candles], s.atr_len)
    else:
        atrs = [fixed_atr] * len(candles)

    res = Result()
    r_hi = r_lo = None
    placed = False
    placed_at = None
    cut_done = close_done = True
    prev_in = False

    # broker state
    entries: dict[int, float] = {}          # side -> stop price
    exits: dict[int, tuple[float, float]] = {}  # side -> (stop, limit)
    pos: Trade | None = None
    close_pending = False

    def close_pos(i: int, price: float, reason: str) -> None:
        nonlocal pos
        pos.exit_bar, pos.exit_price, pos.reason = i, price, reason
        pos = None

    def fill_entry(i: int, side: int, price: float) -> None:
        nonlocal pos
        del entries[side]
        if s.oco:
            entries.clear()
        if pos is not None and pos.side == -side:
            close_pos(i, price, "reverse")
        pos = Trade(side, i, price)
        res.trades.append(pos)

    def triggers(level: float, kind: str, side: int, up: bool) -> bool:
        # which orders a move in direction `up` can reach: buy stops and sell limits going up
        buy = (side == 1) == (kind == "entry")  # entries buy for longs; exits sell for longs
        if kind == "stop" or kind == "entry":
            return up == buy
        return up != buy  # limit

    def pending(i: int) -> list[tuple[float, str, int]]:
        out = [(p, "entry", side) for side, p in entries.items()]
        if pos is not None and pos.side in exits:
            st, lm = exits[pos.side]
            out += [(st, "stop", pos.side), (lm, "limit", pos.side)]
        return out

    def execute(i: int, level: float, kind: str, side: int, price: float) -> None:
        if kind == "entry":
            fill_entry(i, side, price)
        else:
            close_pos(i, price, "SL" if kind == "stop" else "TP")

    def move(i: int, a: float, b: float) -> None:
        """Walk price from a to b, filling orders in the order they are reached."""
        up = b >= a
        while True:
            hits = [(lv, k, sd) for lv, k, sd in pending(i)
                    if triggers(lv, k, sd, up)
                    and (a <= lv <= b if up else b <= lv <= a)]
            if not hits:
                return
            # nearest first; at the same price an exit goes before an entry
            lv, k, sd = min(hits, key=lambda h: (abs(h[0] - a), h[1] == "entry"))
            execute(i, lv, k, sd, lv)
            a = lv

    def gap_fills(i: int, o: float) -> None:
        """Orders the open has already passed fill at the open."""
        while True:
            hits = []
            for lv, k, sd in pending(i):
                buy = (sd == 1) == (k == "entry")
                stop = k in ("entry", "stop")
                if stop and ((buy and o > lv) or (not buy and o < lv)):
                    hits.append((lv, k, sd))
                if not stop and ((not buy and o > lv) or (buy and o < lv)):
                    hits.append((lv, k, sd))
            if not hits:
                return
            lv, k, sd = min(hits, key=lambda h: h[1] == "entry")
            execute(i, lv, k, sd, o)

    for i, c in enumerate(candles):
        # ── broker, during the bar ──
        if close_pending:
            if pos is not None:
                close_pos(i, c.open, "EOD")
            close_pending = False
        gap_fills(i, c.open)
        path = [c.open, c.high, c.low, c.close] if c.high - c.open <= c.open - c.low \
            else [c.open, c.low, c.high, c.close]
        for a, b in zip(path, path[1:]):
            move(i, a, b)

        # ── script, on the bar's close ──
        time_close = c.time + tf_ms
        in_range = tf_minutes < 1440 and in_session(minute_of_day(c.time))
        range_end = in_range and not in_session(minute_of_day(time_close))

        new_range = in_range and (not prev_in or (i > 0 and c.time - candles[i - 1].time > GAP))
        if new_range:
            r_hi, r_lo, placed = c.high, c.low, False
        elif in_range:
            r_hi, r_lo = max(r_hi, c.high), min(r_lo, c.low)

        place_now = not placed and r_hi is not None and (range_end or (prev_in and not in_range))
        if place_now and atrs[i] is not None and r_hi > r_lo:
            buf = s.atr_buf * atrs[i]
            mid = (r_hi + r_lo) / 2
            le = r_hi + buf
            lsl = mid if s.sl_mode == "Range midpoint" else r_lo - buf
            ltp = le + s.rr * (le - lsl)
            se = r_lo - buf
            ssl = mid if s.sl_mode == "Range midpoint" else r_hi + buf
            stp = se - s.rr * (ssl - se)
            entries[1], entries[-1] = le, se
            exits[1], exits[-1] = (lsl, ltp), (ssl, stp)
            res.levels.append(Levels(i, r_hi, r_lo, le, lsl, ltp, se, ssl, stp))
            placed_at = time_close if range_end else c.time
            cut_done, close_done = not s.use_cut, not s.use_close
        if place_now:
            placed = True

        live_for = None if placed_at is None else (time_close - placed_at) / MINUTE

        if not cut_done and live_for >= cut_after:
            entries.clear()
            cut_done = True
        if not close_done and live_for >= close_after:
            entries.clear()
            exits.clear()
            close_pending = True
            close_done = cut_done = True

        prev_in = in_range
    return res
