"""Sharpest-6h paper sprint bot (pure stdlib, agent-fun/replay/v2).

Idea: pump.fun curves mostly die; the few that pay show early, broad,
buy-dominated inflow while price is still only modestly above launch.
So: wait for proof of a crowd (many distinct buyers, buy volume clearly
beating sell volume, price up but not already vertical), stake small
(0.14-0.25 SOL of the 10 SOL paper stack, usually capped by the harness size
cap), and exit mechanically -- take profit, trailing stop off the peak,
hard stop, stall/time exits, and an immediate exit if the creator dumps.
A pacing layer guarantees the guardrail (>=20 distinct round trips of
>=0.01 SOL) with tiny filler probes late in the window if the selective
filter has not produced enough trades, and a drawdown brake shrinks
stakes if equity sags. Deterministic: no clock, no randomness.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
WINDOW_SLOTS = 54_000          # ~6h of Solana slots; pacing reference only
TARGET_DISTINCT = 30           # guardrail needs 20; aim above it
BASE_STAKE = int(0.14 * SOL)
MAX_STAKE = int(0.25 * SOL)
FILLER_STAKE = int(0.014 * SOL)
MIN_BUY = int(0.012 * SOL)     # above the 0.01 SOL round-trip floor
BUY_SLIPPAGE_BPS = 1200
SELL_SLIPPAGE_BPS = 1_000

TAKE_PROFIT = 0.38
TRAIL_ARM = 0.16               # trailing stop arms once up this much
TRAIL_DROP = 0.12              # sell if price falls this far off peak
STOP_LOSS = -0.15
MAX_HOLD_SLOTS = 1_500         # ~16 min; sprint, not marriage
STALL_SLOTS = 700              # no trades on the curve for ~5 min


class Mint:
    __slots__ = ("created", "creator", "first_price", "price", "peak",
                 "buyers", "trades", "recent", "last_trade_slot",
                 "creator_sold", "entered", "entry_slot", "entry_peak_ratio")

    def __init__(self, slot):
        self.created = slot
        self.creator = None
        self.first_price = None
        self.price = None
        self.peak = None
        self.buyers = set()
        self.trades = 0
        self.recent = deque(maxlen=24)   # (is_buy, quote_lamports)
        self.last_trade_slot = slot
        self.creator_sold = False
        self.entered = False
        self.entry_slot = None
        self.entry_peak_ratio = 1.0


mints = {}
first_slot = None
entered_distinct = 0
peak_equity = None


def price_of(vq, vt):
    return vq / vt if vt > 0 else None


def observe(batch):
    for e in batch["events"]:
        mint = e["mint"]
        m = mints.get(mint)
        if m is None:
            m = Mint(e["slot"])
            mints[mint] = m
        kind = e["event"]
        if kind == "CreateEvent":
            m.created = e["slot"]
            m.creator = e.get("creator")
            p = price_of(int(e["virtual_quote_reserves"]),
                         int(e["virtual_token_reserves"]))
            if p:
                m.first_price = m.price = m.peak = p
        elif kind == "TradeEvent":
            m.trades += 1
            m.last_trade_slot = e["slot"]
            if m.creator is None:
                m.creator = e.get("creator")
            q = int(e.get("quote_amount") or e.get("sol_amount") or 0)
            m.recent.append((bool(e["is_buy"]), q))
            if e["is_buy"]:
                m.buyers.add(e["user"])
            elif m.creator and e["user"] == m.creator:
                m.creator_sold = True
            p = price_of(int(e["virtual_quote_reserves"]),
                         int(e["virtual_token_reserves"]))
            if p:
                if m.first_price is None:
                    m.first_price = p
                m.price = p
                if m.peak is None or p > m.peak:
                    m.peak = p


def flow(m):
    buy = sum(q for is_buy, q in m.recent if is_buy)
    sell = sum(q for is_buy, q in m.recent if not is_buy)
    return buy, sell


def score(m, slot, loosen):
    """None if not buyable now, else a quality score (higher better)."""
    if m.entered or m.creator_sold or m.price is None or m.first_price is None:
        return None
    age = slot - m.created
    if age < 15 or age > 1_800:
        return None
    min_trades = 20 if loosen == 0 else (12 if loosen == 1 else 6)
    min_buyers = 14 if loosen == 0 else (8 if loosen == 1 else 4)
    if m.trades < min_trades or len(m.buyers) < min_buyers:
        return None
    if slot - m.last_trade_slot > 250:
        return None
    buy, sell = flow(m)
    if buy + sell <= 0:
        return None
    buy_share = buy / (buy + sell)
    min_share = 0.76 if loosen == 0 else (0.66 if loosen == 1 else 0.55)
    if buy_share < min_share:
        return None
    runup = m.price / m.first_price - 1.0
    max_runup = 1.6 if loosen == 0 else 3.0
    if runup < 0.25 or runup > max_runup:
        return None
    # Prefer: broad crowd, dominant inflow, moderate runup, fresh curve.
    return (len(m.buyers) * 2.0 + buy_share * 30.0
            + min(runup, 1.2) * 10.0 - age / 600.0)


def equity(state):
    total = state.cash
    for mint, pos in state.positions.items():
        curve = state.curves.get(mint)
        if curve and curve.virtual_token_reserves > 0:
            total += pos.token_amount * curve.virtual_quote_reserves // curve.virtual_token_reserves
        else:
            total += pos.cost_lamports
    return total


def on_batch(state, batch):
    global first_slot, entered_distinct, peak_equity
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    observe(batch)
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []

    eq = equity(state)
    if peak_equity is None or eq > peak_equity:
        peak_equity = eq
    dd = 1.0 - eq / peak_equity if peak_equity else 0.0

    # --- exits first: free the position slots for fresh candidates ---
    selling = set()
    for mint, pos in list(state.positions.items()):
        m = mints.get(mint)
        curve = state.curves.get(mint)
        if curve is None or curve.complete or pos.cost_lamports <= 0:
            continue
        if curve.virtual_token_reserves <= 0:
            continue
        value = pos.token_amount * curve.virtual_quote_reserves / curve.virtual_token_reserves
        ratio = value / pos.cost_lamports  # gross of sell fees (~1.25%)
        if m is not None and ratio > m.entry_peak_ratio:
            m.entry_peak_ratio = ratio
        held = slot - m.entry_slot if m is not None and m.entry_slot else 0
        stall = slot - m.last_trade_slot if m is not None else 0
        reason = (
            ratio >= 1.0 + TAKE_PROFIT
            or ratio <= 1.0 + STOP_LOSS
            or (m is not None and m.entry_peak_ratio >= 1.0 + TRAIL_ARM
                and ratio <= m.entry_peak_ratio * (1.0 - TRAIL_DROP))
            or (m is not None and m.creator_sold and ratio < 1.05)
            or held > MAX_HOLD_SLOTS
            or (stall > STALL_SLOTS and ratio < 1.10)
        )
        if reason and len(orders) < caps["max_orders_per_batch"]:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": pos.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            selling.add(mint)

    # --- pacing: how selective can we afford to stay? ---
    elapsed = slot - first_slot
    frac = min(1.0, elapsed / WINDOW_SLOTS)
    needed = TARGET_DISTINCT * frac
    loosen = 0
    if entered_distinct < needed - 6:
        loosen = 1
    if elapsed > WINDOW_SLOTS * 0.72 and entered_distinct < 24:
        loosen = 2
    if elapsed > WINDOW_SLOTS * 0.88 and entered_distinct < 22:
        loosen = 2

    stake_scale = 1.0
    if dd > 0.06:
        stake_scale = 0.6
    if dd > 0.12:
        stake_scale = 0.35

    slots_free = caps["max_open_positions"] - state.committed_position_count() + len(selling)
    if slots_free <= 0 or dd > 0.30:
        return orders

    # Pace entries across the window: dev grade showed 185 trades bleeding
    # fees; cap total entries near the guardrail target instead.
    entry_budget = 10 + int(28 * frac)
    if entered_distinct >= entry_budget and loosen < 2:
        return orders
    if entered_distinct >= 44:
        return orders

    candidates = []
    for mint, m in mints.items():
        if mint in state.positions:
            continue
        s = score(m, slot, loosen)
        if s is not None:
            candidates.append((s, mint))
    candidates.sort(key=lambda t: (-t[0], t[1]))

    for s, mint in candidates:
        if slots_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        cap = state.max_buy_lamports(mint)
        if cap < MIN_BUY:
            continue
        if loosen == 2 and s < 12:
            stake = FILLER_STAKE
        else:
            stake = int(BASE_STAKE * stake_scale * (1.25 if s > 55 else 1.0))
            stake = max(MIN_BUY, min(MAX_STAKE, stake))
        amount = min(int(cap * 0.7), stake)
        if amount < MIN_BUY or free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        free -= amount + tx
        slots_free -= 1
        m = mints[mint]
        m.entered = True
        m.entry_slot = slot
        m.entry_peak_ratio = 1.0
        entered_distinct += 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
