"""Senja Sprint: a regime-aware momentum allocator for hourly Solana bars.

The bot speaks the agent-fun/bars-replay/v1 hello/batch/orders protocol via
the vendored shim. On every bar it scores each symbol by volatility-scaled
momentum over several lookbacks, reads the market regime from the median
symbol, and steers the book toward the strongest names only while the
regime supports being invested. In a falling tape it parks in cash, which
is how it tries to finish ahead of a buy-and-hold book; in a rising tape
it concentrates (within the per-symbol weight cap) on the leaders.

Rebalancing uses a wide dead-band so the 10 bps fee is paid rarely, and a
per-position stop cuts a holding that has fallen well below its cost.
Everything is deterministic: no clock, no environment, no randomness.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- tunables -------------------------------------------------------------
LOOKBACKS = ((6, 0.45), (18, 0.35), (42, 0.20))  # (hours, weight) momentum mix
MAX_WEIGHT = 0.245       # stay a hair under the 25% cap
DEAD_BAND = 0.09         # ignore target drifts smaller than this share of equity
MIN_TRADE_SHARE = 0.02   # never send an order below this share of equity
STOP_LOSS = -0.028       # exit a holding down this much from its cost
TREND_EXIT = -0.006      # exit when price sits this far under its 24h mean
SLIPPAGE_BPS = 250       # generous bound; impact on these pools is tiny
REGIME_FLOOR = 0.06      # exposure kept even in a weak regime (trade count)
WARM_BARS = 8            # bars of history before the first allocation
REBALANCE_EVERY = 8      # hours between allocation reviews (stops checked hourly)

closes = {}   # symbol -> list of closes, oldest first
orders_sent = 0


def _ret(series, hours):
    """Return over the last `hours` bars, or None without enough history."""
    if len(series) <= hours:
        return None
    start = series[-hours - 1]
    if start <= 0:
        return None
    return series[-1] / start - 1.0


def _vol(series, hours=24):
    """Stdev of hourly log returns over the recent window (floor applied)."""
    tail = series[-(hours + 1):]
    if len(tail) < 4:
        return 0.01
    rets = [math.log(b / a) for a, b in zip(tail, tail[1:]) if a > 0 and b > 0]
    if len(rets) < 3:
        return 0.01
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return max(math.sqrt(var), 0.002)


def _score(series):
    """Volatility-scaled momentum: strong, steady climbers rank highest."""
    total = 0.0
    weight = 0.0
    vol = _vol(series)
    for hours, w in LOOKBACKS:
        r = _ret(series, hours)
        if r is None:
            continue
        total += w * r / (vol * math.sqrt(hours))
        weight += w
    if weight == 0:
        return None
    return total / weight


def _median(values):
    vals = sorted(values)
    n = len(vals)
    if n == 0:
        return 0.0
    mid = n // 2
    return vals[mid] if n % 2 else 0.5 * (vals[mid - 1] + vals[mid])


def _regime(series_by_symbol):
    """Exposure scale 0..1 from the median symbol's 18h drift.

    A median coin up ~2% over 18h earns full exposure; down ~2% earns the
    floor. The ramp is smooth so the book does not flip on one noisy bar.
    """
    drifts = []
    for series in series_by_symbol.values():
        r = _ret(series, 18)
        if r is None:
            r = _ret(series, 12)
        if r is None:
            r = _ret(series, 6)
        if r is not None:
            drifts.append(r)
    if not drifts:
        return REGIME_FLOOR
    med = _median(drifts)
    scale = 0.5 + med / 0.02
    return max(REGIME_FLOOR, min(1.0, scale))


def _targets(state):
    """Desired weight per symbol for this bar.

    Picking hourly winners whipsaws: the score that looks strong after a
    bounce is exactly the name about to give it back. The durable edge in
    a 72-hour window is the regime call itself, so exposure is spread
    evenly across the whole universe when the tape supports being long,
    with a mild tilt toward the steadier climbers, and parked in cash
    when it does not.
    """
    exposure = _regime(closes)
    if exposure <= REGIME_FLOOR + 0.01:
        # Weak tape: only a token probe in the single strongest name, so
        # the book still trades without renting the downtrend.
        scored = [(s, sym) for sym, series in closes.items()
                  if (s := _score(series)) is not None]
        if not scored:
            return {}
        scored.sort(reverse=True)
        return {scored[0][1]: REGIME_FLOOR}
    symbols = sorted(closes)
    base = exposure / len(symbols)
    tilts = {}
    for sym in symbols:
        s = _score(closes[sym])
        tilts[sym] = max(0.5, min(1.6, 1.0 + 0.25 * (s or 0.0)))
    norm = sum(tilts.values()) / len(symbols)
    return {sym: min(MAX_WEIGHT, base * tilts[sym] / norm) for sym in symbols}


def on_batch(state, batch):
    global orders_sent
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    seen = max((len(v) for v in closes.values()), default=0)
    if seen <= WARM_BARS:
        return []

    equity = state.equity
    if equity <= 0:
        return []
    # Allocation reviews run on a slow clock; between them only the
    # stop-loss may trade, so hourly noise cannot churn the book.
    review = (seen - WARM_BARS) % REBALANCE_EVERY == 1 or not state.positions
    targets = _targets(state) if review else {}
    orders = []

    # Sells first: stop-loss exits, then trims toward target.
    for symbol, holding in sorted(state.positions.items()):
        if holding.qty <= 0:
            continue
        value = state.value(symbol, holding.qty)
        if value <= 0:
            continue
        pnl = value / holding.cost - 1.0 if holding.cost > 0 else 0.0
        target_value = targets.get(symbol, 0.0) * equity
        series = closes.get(symbol, [])
        trend_broken = False
        if len(series) >= 24:
            mean24 = sum(series[-24:]) / 24
            trend_broken = mean24 > 0 and series[-1] / mean24 - 1.0 <= TREND_EXIT
        if pnl <= STOP_LOSS or (review and trend_broken and symbol not in targets):
            sell_value = value
        elif review and value - target_value > DEAD_BAND * equity:
            sell_value = value - target_value
        else:
            continue
        if sell_value < MIN_TRADE_SHARE * equity and sell_value < value:
            continue
        qty = holding.qty if sell_value >= value else int(holding.qty * sell_value / value)
        if qty > 0:
            orders.append({
                "side": "sell",
                "symbol": symbol,
                "qty": qty,
                "max_slippage_bps": SLIPPAGE_BPS,
            })

    # Buys: top up leaders that sit well below target, cash permitting.
    # (Sale proceeds from this same reply cannot fund these buys.)
    cash = state.cash
    for symbol in sorted(targets, key=lambda s: -targets[s]):
        held = state.positions.get(symbol)
        value = state.value(symbol, held.qty) if held else 0
        gap = targets[symbol] * equity - value
        if gap <= DEAD_BAND * equity:
            continue
        spend = int(min(gap, cash, state.weight_room(symbol)))
        if spend < MIN_TRADE_SHARE * equity:
            continue
        orders.append({
            "side": "buy",
            "symbol": symbol,
            "notional_quote_units": spend,
            "max_slippage_bps": SLIPPAGE_BPS,
        })
        cash -= spend

    orders_sent += len(orders)
    return orders[:16]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
