"""Polar Night SOL Hourly Sprint: breadth-gated, volatility-aware rotation.

The scored window is 72 hourly bars over seven Solana-ecosystem assets,
ranked by paper net PnL, and only a bot that beats equal-weight
buy-and-hold of the whole universe can place.  That benchmark is fully
invested from the first bar, laggards included, so beating it needs two
edges at once: be nearly as invested as it is when the tape is rising
(otherwise a green three days is lost by sitting in cash), and refuse
to own the names that are dragging when it is not.

Regime first, names second
--------------------------
Every bar the bot measures market breadth: how many symbols have a
positive 12-bar return, and the median 12-bar return.  Breadth sets
the exposure budget -- up to five names at roughly 18% of equity each
when at least five of seven symbols are rising (about 90% invested,
close to buy-and-hold but concentrated in the leaders), three names
in a mixed tape, and at most two smaller positions when breadth is
poor.  In a falling tape the budget shrinks toward cash, which is
where the margin over a fully-invested benchmark is actually made.

Ranking inside the budget
-------------------------
Each unheld symbol is scored by trend efficiency: a blend of its
4/12/24-bar returns (recent hours weighted most) divided by its
hourly-return volatility over the last 24 bars, with a floor so a
near-flat series cannot explode the score.  Two adjustments keep the
bot from chasing: a symbol whose 4-bar move is already several
volatility units is penalised for extension (hourly crypto moves
mean-revert after a vertical hour), and a close below the 8-bar EMA
while that EMA sits under the 21-bar EMA disqualifies entry outright.
Position size is inverse-volatility scaled around the regime's base
weight and capped under the 25% harness weight limit, so a wild
memecoin automatically gets a smaller slice than a steady major.

Exits and churn control
-----------------------
Holdings are checked every bar: an adaptive trailing stop (the wider
of 2.4% and 2.6 hourly-volatility units, capped at 5.5%) from the
post-entry peak, a hard stop 4.5% under cost, or a decisive break
below the 21-bar EMA.  A sold symbol cools down for six bars before
it can be re-bought, which stops fee-burning flip-flops around a
single level; entries only happen on a four-bar cadence for the same
reason.  Orders carry a 4% slippage cap -- wide enough for a normal
next-open fill, tight enough to refuse a gap that would invalidate
the signal -- and a buy is skipped if the pool-depth impact estimate
alone would cost more than 0.8%.

An equity-drawdown brake sits above all of it: once the account is
more than 5% under its in-window equity peak, the exposure budget is
cut to at most two names at 60% size until equity recovers to within
2.5% of the peak.  Breadth can look fine while the bot's own picks
are bleeding (a rotation that keeps buying the wrong leader), and in
that state adding fresh positions at full size is how a 5% dip
becomes the 25% drawdown that voids the entry.  The brake releases
on recovery rather than latching for the rest of the window, so a
bot that stabilises can still participate in a later rally.

Guardrail
---------
The contest requires at least eight trades.  If a dead tape has kept
the order count under eight by tradable bar 36, small 5% probe buys
in the best-ranked unheld symbols top it up, and probes still held at
bar 54 are sold again.  Probes are sized to satisfy the floor without
letting it dominate the result, and no fresh position opens after
bar 66 of the 72-bar window.

Everything is deterministic: fixed parameters, symbol-name tie
breaks, no clock, no environment, no randomness, no disk.  State is
the close history, a post-entry peak and cooldown per symbol, the
probe set, and an order counter.
"""

import math
import os
import sys

# The vendored protocol shim sits beside this file; the grader runs
# with -P, so put vendor/ on the path explicitly before importing.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- Fixed strategy parameters, chosen for a 72-bar hourly window ---
CADENCE = 4               # bars between entry checks
LOOKBACKS = (4, 12, 24)   # return legs of the trend blend
LOOKBACK_WEIGHTS = (0.45, 0.35, 0.20)
VOL_WINDOW = 24           # hourly returns used for volatility
VOL_FLOOR = 0.0035        # denominator floor, stops flat-series blowups
VOL_REFERENCE = 0.008     # hourly vol at which sizing is unscaled
EMA_FAST = 8
EMA_SLOW = 21
MIN_BLEND = 0.002         # minimum blended return to enter
MIN_SCORE = 0.35          # minimum trend-efficiency score to enter
EXTENSION_SIGMA = 3.0     # 4-bar move (in vol units) that starts penalising
TRAIL_FLOOR = 0.024       # tightest trailing stop
TRAIL_CAP = 0.055         # widest trailing stop
TRAIL_SIGMA = 2.6         # trailing stop width in hourly-vol units
HARD_STOP = -0.045        # sell 4.5% under cost regardless of trend
EMA_EXIT_BUFFER = 0.004   # close must be 0.4% under slow EMA to exit
COOLDOWN_BARS = 6         # bars before a sold symbol can be re-bought
MAX_WEIGHT = 0.23         # per-name cap, inside the 25% harness cap
MAX_IMPACT_BPS = 80       # skip buys whose pool impact alone exceeds this
SLIPPAGE_BPS = 400        # refuse fills gapping >4% from the signal close
PROBE_BAR = 36            # tradable bar by which activity is topped up
PROBE_SELL_BAR = 54       # probes still held here are sold
PROBE_WEIGHT = 0.05       # probe size as an equity fraction
MIN_ORDERS = 8            # contest minimum-trades guardrail
LAST_ENTRY_BAR = 66       # no fresh buys this late in a 72-bar window
BRAKE_DRAWDOWN = 0.05     # equity drawdown that arms the brake
BRAKE_RELEASE = 0.025     # drawdown the brake releases at
BRAKE_SIZE_SCALE = 0.6    # position-size scale while the brake is armed

closes_by_symbol = {}     # symbol -> [close, ...], one per batch
peak_by_symbol = {}       # symbol -> highest close since entry
cooldown_until = {}       # symbol -> tradable bar when re-entry is allowed
probe_symbols = set()     # symbols bought only for the activity floor
orders_sent = 0
equity_peak = 0           # highest equity seen in the scored window
brake_armed = False       # drawdown brake state (hysteresis, see above)


def ema_of(values, span):
    """Exponential moving average seeded with the first value.

    Seeding instead of an SMA warm-up keeps the filter defined on the
    first close; over the last 90 closes the seed's influence has
    long decayed by the time the filter matters.
    """
    k = 2.0 / (span + 1)
    avg = float(values[0])
    for value in values[1:]:
        avg = value * k + avg * (1.0 - k)
    return avg


def trailing_return(closes, bars):
    """Return over the last `bars` bars, or None if history is short.

    Strict inequality: with exactly `bars` closes there is no anchor
    bar `bars` back, and silently shortening the window would change
    what the score means from symbol to symbol.
    """
    if len(closes) <= bars:
        return None
    return closes[-1] / closes[-1 - bars] - 1.0


def hourly_volatility(closes):
    """Stdev of the last VOL_WINDOW hourly returns (0.0 if too short)."""
    if len(closes) <= VOL_WINDOW:
        return 0.0
    rets = [closes[i] / closes[i - 1] - 1.0
            for i in range(len(closes) - VOL_WINDOW, len(closes))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var)


def breadth():
    """(rising count, measured count, median 12-bar return).

    Breadth is the regime signal: a rally carried by one memecoin
    while six names fall is not a tape to be 90% invested in, however
    good that one name looks.
    """
    values = []
    for closes in closes_by_symbol.values():
        ret = trailing_return(closes, 12)
        if ret is not None:
            values.append(ret)
    if not values:
        return 0, 0, 0.0
    rising = sum(1 for v in values if v > 0)
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        median = ordered[mid]
    else:
        median = 0.5 * (ordered[mid - 1] + ordered[mid])
    return rising, len(values), median


def exposure_budget():
    """(max names, base weight) for the current breadth regime."""
    rising, measured, median = breadth()
    if measured == 0:
        return 3, 0.16
    share = rising / measured
    if share >= 0.7 and median > 0.003:
        return 5, 0.18      # broad rally: near buy-and-hold exposure
    if share >= 0.45 and median > -0.004:
        return 3, 0.18      # mixed tape: leaders only
    if share >= 0.28:
        return 2, 0.13      # weak tape: small, selective
    return 1, 0.10          # falling tape: mostly cash


def rank_symbols(state, excluded, tradable):
    """Rank enterable symbols by trend efficiency, best first.

    Returns (score, blend, volatility, symbol) tuples; the symbol
    name breaks ties so replays are byte-identical.  Held, just-sold
    and cooling-down symbols are excluded, as are symbols whose fast
    EMA is under the slow EMA with price below both (a downtrend the
    blend can still flatter after one bounce hour).
    """
    ranked = []
    for symbol in sorted(state.symbols):
        if symbol in state.positions or symbol in excluded:
            continue
        if tradable < cooldown_until.get(symbol, -1):
            continue
        closes = closes_by_symbol.get(symbol, [])
        legs = [trailing_return(closes, bars) for bars in LOOKBACKS]
        if any(leg is None for leg in legs) or not closes:
            continue
        blend = sum(w * leg for w, leg in zip(LOOKBACK_WEIGHTS, legs))
        vol = hourly_volatility(closes)
        score = blend / (VOL_FLOOR + vol)
        # Extension penalty: a 4-bar move beyond EXTENSION_SIGMA
        # volatility units is stretched; scale the score down in
        # proportion to the overshoot instead of banning it, so a
        # genuinely exceptional trend can still rank.
        stretch = legs[0] / (2.0 * (VOL_FLOOR + vol))
        if stretch > EXTENSION_SIGMA:
            score *= EXTENSION_SIGMA / stretch
        window = closes[-90:]
        if closes[-1] < ema_of(window, EMA_FAST) < ema_of(window, EMA_SLOW):
            continue
        ranked.append((score, blend, vol, symbol))
    ranked.sort(key=lambda item: (-item[0], item[3]))
    return ranked


def buy_order(state, symbol, weight, cash_left):
    """A buy sized by target weight, cash, weight room and impact.

    Returns (order, amount) or (None, 0) when the sized amount falls
    under the harness minimum notional (with a small absolute floor
    so dust orders never go out) or the pool is too thin for it.
    """
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    amount = min(int(state.equity * weight), cash_left,
                 state.weight_room(symbol))
    if amount < max(min_notional, 50_000_000):
        return None, 0
    impact = state.impact_bps(symbol, amount)
    if impact is not None and impact > MAX_IMPACT_BPS:
        return None, 0
    order = {"side": "buy", "symbol": symbol,
             "notional_quote_units": amount,
             "max_slippage_bps": SLIPPAGE_BPS}
    return order, amount


def sized_weight(base_weight, vol):
    """Inverse-volatility position size around the regime base.

    A name twice as volatile as the reference gets about 60% of the
    base slice; a calm name up to 140%, never past MAX_WEIGHT.
    """
    if vol <= 0:
        return base_weight
    scale = VOL_REFERENCE / vol
    scale = max(0.6, min(1.4, scale))
    return min(MAX_WEIGHT, base_weight * scale)


def on_batch(state, batch):
    """One hourly batch: record closes, exit losers, maybe enter."""
    global orders_sent, equity_peak, brake_armed

    # Record closes even during warm-up so indicators are ready the
    # moment the scored window opens.
    for symbol in state.symbols:
        close = state.close(symbol)
        if close is not None:
            closes_by_symbol.setdefault(symbol, []).append(close)
    if state.warming_up:
        return []

    tradable = state.seq - state.warmup_bars
    orders = []
    sold = set()

    # --- Equity-drawdown brake (hysteresis) ---------------------------
    equity_peak = max(equity_peak, state.equity)
    drawdown = 1.0 - state.equity / equity_peak if equity_peak else 0.0
    if drawdown > BRAKE_DRAWDOWN:
        brake_armed = True
    elif drawdown < BRAKE_RELEASE:
        brake_armed = False

    # --- Exits, every bar -------------------------------------------
    # Full sells only: partial trims would just pay the fee twice in
    # a window this short.  Probe holdings are exempt from the trend
    # exit until their scheduled sell bar, so the activity floor is
    # not undone by an early wiggle; hard and trailing stops apply.
    for symbol, holding in sorted(state.positions.items()):
        closes = closes_by_symbol.get(symbol, [])
        if not closes:
            continue
        peak_by_symbol[symbol] = max(
            peak_by_symbol.get(symbol, closes[-1]), closes[-1])
        vol = hourly_volatility(closes)
        trail = max(TRAIL_FLOOR, min(TRAIL_CAP, TRAIL_SIGMA * vol))
        trail_hit = closes[-1] / peak_by_symbol[symbol] - 1.0 < -trail
        value = state.value(symbol, holding.qty)
        hard_hit = holding.cost > 0 and value < holding.cost * (1.0 + HARD_STOP)
        trend_broken = closes[-1] < ema_of(closes[-90:], EMA_SLOW) * (
            1.0 - EMA_EXIT_BUFFER)
        probe_due = symbol in probe_symbols and tradable >= PROBE_SELL_BAR
        if trail_hit or hard_hit or probe_due or (
                trend_broken and symbol not in probe_symbols):
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": holding.qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
            sold.add(symbol)
            peak_by_symbol.pop(symbol, None)
            probe_symbols.discard(symbol)
            cooldown_until[symbol] = tradable + COOLDOWN_BARS

    max_names, base_weight = exposure_budget()
    if brake_armed:
        max_names = min(max_names, 2)
        base_weight *= BRAKE_SIZE_SCALE
    ranked = rank_symbols(state, sold, tradable)
    held_after = len(state.positions) - len(sold)
    slots = max_names - held_after
    cash_left = state.cash

    # --- Activity guardrail ------------------------------------------
    # Only fires in a tape so weak that normal entries never came;
    # buys the best-ranked unheld names small, regardless of gates.
    probing = (tradable >= PROBE_BAR and tradable < PROBE_SELL_BAR
               and orders_sent + len(orders) < MIN_ORDERS)
    if probing:
        needed = MIN_ORDERS - (orders_sent + len(orders))
        probe_slots = max(2, slots)
        for _score, _blend, _vol, symbol in ranked:
            if needed <= 0 or probe_slots <= 0:
                break
            order, amount = buy_order(state, symbol, PROBE_WEIGHT, cash_left)
            if order is None:
                continue
            orders.append(order)
            cash_left -= amount
            probe_slots -= 1
            needed -= 1
            probe_symbols.add(symbol)
        orders_sent += len(orders)
        return orders

    # --- Normal entries on the cadence -------------------------------
    if tradable % CADENCE == 0 and tradable <= LAST_ENTRY_BAR and slots > 0:
        for score, blend, vol, symbol in ranked:
            if slots <= 0:
                break
            if blend <= MIN_BLEND or score <= MIN_SCORE:
                continue
            weight = sized_weight(base_weight, vol)
            order, amount = buy_order(state, symbol, weight, cash_left)
            if order is None:
                continue
            orders.append(order)
            cash_left -= amount
            slots -= 1

    orders_sent += len(orders)
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)
