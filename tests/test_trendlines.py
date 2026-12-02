"""Unit tests for the swing and trendline rules, on hand-made price paths.

Each path walks one price unit per bar between waypoints. Every bar has high = low = close,
ATR is fixed at 1 and the reversal distance is 3, so a swing is fixed on the bar where
price is 3 units back from the extreme.
"""

from trendlines import Bar, Event, run


def path(*waypoints: int) -> tuple[list[Bar], list[int]]:
    """Bars walking one unit per bar through the waypoints, and the bar index of each waypoint."""
    prices = [waypoints[0]]
    index = [0]
    for a, b in zip(waypoints, waypoints[1:]):
        step = 1 if b > a else -1
        prices.extend(range(a + step, b + step, step))
        index.append(len(prices) - 1)
    return [Bar(p, p, p) for p in prices], index


def events(bars: list[Bar], **kw) -> list[Event]:
    return run(bars, rev_mult=3.0, fixed_atr=1.0, **kw).events


def kinds(evs: list[Event]) -> list[tuple[str, float]]:
    return [(e.kind, e.price) for e in evs]


def test_first_swings_get_no_label():
    bars, _ = path(10, 20, 14, 18)
    assert events(bars) == []


def test_higher_high_is_labelled_when_its_swing_is_fixed():
    bars, w = path(10, 20, 14, 24, 21)
    evs = events(bars)
    assert kinds(evs) == [("HH", 24)]
    assert evs[0].bar == w[3]          # drawn on the high itself
    assert evs[0].confirm == w[4]      # decided 3 units lower


def test_higher_low_waits_for_a_break_of_the_previous_high():
    # L2 = 18 is fixed at 21, but only becomes an HL once price trades above 24
    bars, w = path(10, 20, 14, 24, 18, 24)
    assert kinds(events(bars)) == [("HH", 24)]

    bars, w = path(10, 20, 14, 24, 18, 25)
    evs = events(bars)
    assert kinds(evs) == [("HH", 24), ("HL", 18)]
    assert evs[1].bar == w[4]
    assert evs[1].confirm == w[5]      # the bar that breaks 24


def test_higher_low_is_dropped_if_undercut_before_the_break():
    # 18 is pending, price fails at 23 and falls to 17: no HL, the 23 becomes an LH, 17 an LL
    bars, _ = path(10, 20, 14, 24, 18, 23, 17, 20)
    assert kinds(events(bars)) == [("HH", 24), ("LH", 23), ("LL", 17)]


def test_lower_high_mirrors_higher_low():
    # 26 is below the opening 30 and is confirmed once price trades below 20
    bars, w = path(30, 20, 26, 16, 22, 15)
    evs = events(bars)
    assert kinds(evs) == [("LH", 26), ("LL", 16), ("LH", 22)]
    assert evs[2].bar == w[4]
    assert evs[2].confirm == w[5]      # the bar that breaks below 16


def uptrend_bars():
    # Three rising lows 10, 14, 18 that sit within 0.5 of one straight line
    return path(15, 20, 10, 25, 14, 30, 18, 35)


def test_no_uptrend_line_before_three_touches():
    bars, w = uptrend_bars()
    result = run(bars[: w[6] + 4], rev_mult=3.0, fixed_atr=1.0)   # HL 18 not yet confirmed
    assert all(v is None for v in result.up_line)


def test_uptrend_line_through_three_higher_lows():
    bars, w = uptrend_bars()
    result = run(bars, rev_mult=3.0, fixed_atr=1.0)
    l0, l2 = w[2], w[6]
    confirm = next(e.confirm for e in result.events if e.kind == "HL" and e.price == 18)

    assert result.up_line[confirm - 1] is None
    slope = (18 - 10) / (l2 - l0)
    for i in range(confirm, len(bars)):
        assert result.up_line[i] is not None
        assert abs(result.up_line[i] - (10 + slope * (i - l0))) < 1e-9


def test_two_touches_draw_a_line_when_allowed():
    # with two touches the 10 -> 14 line appears as soon as HL 14 is confirmed
    bars, w = uptrend_bars()
    result = run(bars, rev_mult=3.0, fixed_atr=1.0, min_touches=2)
    confirm = next(e.confirm for e in result.events if e.kind == "HL" and e.price == 14)
    assert result.up_line[confirm - 1] is None
    assert result.up_line[confirm] is not None


def test_close_through_the_line_ends_it():
    bars, _ = path(15, 20, 10, 25, 14, 30, 18, 35, 15)
    result = run(bars, rev_mult=3.0, fixed_atr=1.0)
    first = next(i for i, v in enumerate(result.up_line) if v is not None)
    broke = next(i for i in range(first, len(bars)) if result.up_line[i] is None)
    # the line ends on the first bar that closes below it
    line_then = result.up_line[broke - 1] + (result.up_line[broke - 1] - result.up_line[broke - 2])
    assert bars[broke].close < line_then
    assert bars[broke - 1].close >= result.up_line[broke - 1]
    assert all(v is None for v in result.up_line[broke:])


def test_swing_too_far_off_the_line_is_not_a_touch():
    # middle low 12 is 1.85 below the 10 -> 18 line, outside the 0.5 tolerance
    bars, _ = path(15, 20, 10, 25, 12, 30, 18, 35)
    result = run(bars, rev_mult=3.0, fixed_atr=1.0)
    assert all(v is None for v in result.up_line)


# ─── Channels ─────────────────────────────────────────────────────────────────

def channels(res):
    return [ln for ln in res.lines if ln.kind == "channel"]


def test_channel_is_parallel_and_touches_the_farthest_price():
    bars, w = uptrend_bars()
    res = run(bars, rev_mult=3.0, fixed_atr=1.0)
    trend = next(ln for ln in res.lines if ln.kind == "trend")
    (ch,) = channels(res)

    slope = (trend.y2 - trend.y1) / (trend.x2 - trend.x1)
    assert abs((ch.y2 - ch.y1) / (ch.x2 - ch.x1) - slope) < 1e-9     # parallel
    assert ch.x1 == trend.x1 and ch.y1 > trend.y1                     # above the uptrend line

    # contains every bar since the line started, and the farthest one sits on it
    gaps = [ch.price_at(i) - bars[i].high for i in range(trend.x1, len(bars))]
    assert min(gaps) > -1e-9
    assert abs(min(gaps)) < 1e-9


def test_channel_widens_when_price_goes_further():
    bars, w = uptrend_bars()
    short = run(bars[:-3], rev_mult=3.0, fixed_atr=1.0)
    full = run(bars, rev_mult=3.0, fixed_atr=1.0)
    (a,), (b,) = channels(short), channels(full)
    assert b.y1 > a.y1                                                # the rally to 35 pushed it out


def test_channel_ends_with_the_trendline():
    bars, _ = path(15, 20, 10, 25, 14, 30, 18, 35, 15)
    res = run(bars, rev_mult=3.0, fixed_atr=1.0)
    trend = next(ln for ln in res.lines if ln.kind == "trend")
    (ch,) = channels(res)
    assert ch.x2 == trend.x2                                          # both stopped on the break bar


def test_no_channel_when_switched_off():
    bars, _ = uptrend_bars()
    assert channels(run(bars, rev_mult=3.0, fixed_atr=1.0, show_channel=False)) == []
