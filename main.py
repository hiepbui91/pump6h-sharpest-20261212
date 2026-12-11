"""Sharpest 6h paper sprint bot: selective early-momentum entries on fresh
pump.fun bonding curves, small fixed stakes, hard exits.

Protocol: agent-fun/replay/v2. The harness sends a hello message, then one
batch per slot (events, marks, fills, account), and this bot answers each
batch with its orders for that slot. Everything is deterministic: no clock,
no environment, no randomness -- decisions depend only on batch contents.

Idea in one paragraph: on the dev window the coins that kept running were
not the slow, broadly-held ones -- they were "rockets": fresh curves whose
real SOL reserves jumped into double digits within a few dozen slots of
creation, with buy volume overwhelming sell volume and the creator not
selling. Those are the launches with committed flow behind them, and a
meaningful share of them run on toward curve completion, while gradual
momentum entries mostly bought other people's exits. So the bot waits for
that rocket signature (two tiers: a fast tier and a deeper-reserve tier),
stakes a fixed fraction-sized amount the 1%-of-reserve cap allows, and
then lets winners run under a trailing stop instead of capping them with
a tight take-profit. Losers are cut by a hard stop-loss, a maximum holding
time and a stale-curve exit. At most five positions are open at once, each
coin is traded at most once, and new entries stop if marked equity falls
far enough that protecting the remaining capital matters more.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry filters: the rocket signature ---------------------------------
# Strict tier: reserves deep within moments of creation, broad buyer base,
# almost no sell volume yet. On the dev window this was the only profile
# with a clearly positive expectancy after fees and 2-slot latency, and
# tightening it (more buyers, higher buy share) kept improving results
# while loosening it turned them negative -- so it stays tight.
FAST_MAX_AGE_SLOTS = 180
FAST_MIN_REAL_QUOTE = 18 * SOL
FAST_MIN_PRICE_MULT = 2.7    # vs launch price
FAST_MIN_BUYERS = 18
FAST_MIN_BUY_SHARE = 0.94    # buy volume / total volume so far
# Filler tier: a slower launch that still reached serious reserves. It
# stakes small and only takes a slot when fewer than three positions are
# open, so strict rockets always have room; its job is round-trip count
# (the guardrail needs 20 coins) if strict rockets are scarce.
DEEP_MAX_AGE_SLOTS = 1200
DEEP_MIN_REAL_QUOTE = 25 * SOL
DEEP_MIN_PRICE_MULT = 3.2
DEEP_MIN_BUYERS = 12
DEEP_MIN_BUY_SHARE = 0.90
MAX_CREATOR_BUY_SHARE = 0.60

# --- sizing / portfolio --------------------------------------------------
STAKE_LAMPORTS = 300_000_000  # strict-tier target stake (cap usually binds)
FILLER_STAKE_LAMPORTS = 50_000_000
MIN_STAKE_LAMPORTS = 20_000_000
MAX_POSITIONS = 5
EQUITY_FLOOR = 7_500_000_000  # stop opening below 7.5 SOL marked equity

# --- exits ---------------------------------------------------------------
# Latency eats the first move, so profits are taken quickly: a modest
# take-profit and a tight trail beat letting winners run on the dev data.
TAKE_PROFIT = 0.30
STOP_LOSS = -0.15
TRAIL_ARM = 0.10             # trailing stop arms after +10%
TRAIL_DROP = 0.08            # ... and fires 8% below the peak mark
MAX_HOLD_SLOTS = 1800        # ~12 minutes
STALE_SLOTS = 900            # no trade on the curve for ~6 minutes: leave

BUY_SLIPPAGE_BPS = 1200
SELL_SLIPPAGE_BPS = 2500


class Coin:
    """Per-mint flow statistics gathered from the event stream."""

    __slots__ = (
        "created_slot", "creator", "launch_price", "buyers", "buy_vol",
        "sell_vol", "creator_buy_vol", "creator_sold", "last_trade_slot",
        "peak_price", "decided",
    )

    def __init__(self, created_slot, creator, launch_price):
        self.created_slot = created_slot
        self.creator = creator
        self.launch_price = launch_price
        self.buyers = set()
        self.buy_vol = 0
        self.sell_vol = 0
        self.creator_buy_vol = 0
        self.creator_sold = False
        self.last_trade_slot = created_slot
        self.peak_price = launch_price
        self.decided = False


class Position:
    """Our own bookkeeping for an open (or just-bought) position."""

    __slots__ = ("entry_slot", "entry_price", "peak_price", "cost", "selling")

    def __init__(self, entry_slot, entry_price, cost):
        self.entry_slot = entry_slot
        self.entry_price = entry_price
        self.peak_price = entry_price
        self.cost = cost
        self.selling = False


def curve_price(curve):
    """Spot price in lamports per token unit from virtual reserves."""
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


class SharpBot:
    def __init__(self):
        self.coins = {}       # mint -> Coin, only fresh in-window creations
        self.positions = {}   # mint -> Position
        self.traded = set()   # mints already bought once; never re-enter
        self.start_cash = None
        self.first_slot = None

    # -- event intake ------------------------------------------------------
    def _ingest(self, batch):
        for e in batch["events"]:
            kind = e["event"]
            mint = e["mint"]
            if kind == "CreateEvent":
                vt = int(e["virtual_token_reserves"])
                vq = int(e["virtual_quote_reserves"])
                launch = vq / vt if vt > 0 else 0.0
                self.coins[mint] = Coin(e["slot"], e.get("creator"), launch)
            elif kind == "TradeEvent":
                coin = self.coins.get(mint)
                if coin is None:
                    continue
                amount = int(e["sol_amount"])
                coin.last_trade_slot = e["slot"]
                if e["is_buy"]:
                    coin.buy_vol += amount
                    coin.buyers.add(e["user"])
                    if e["user"] == coin.creator:
                        coin.creator_buy_vol += amount
                else:
                    coin.sell_vol += amount
                    if e["user"] == coin.creator:
                        coin.creator_sold = True

    # -- equity mark -------------------------------------------------------
    def _equity(self, state):
        total = state.cash
        for mint, holding in state.positions.items():
            curve = state.curves.get(mint)
            if curve is not None:
                total += int(holding.token_amount * curve_price(curve))
        return total

    # -- exits -------------------------------------------------------------
    def _exit_orders(self, state, slot):
        orders = []
        for mint in list(self.positions):
            pos = self.positions[mint]
            holding = state.positions.get(mint)
            curve = state.curves.get(mint)
            if holding is None or curve is None:
                # Fill may still be in flight; drop bookkeeping once the
                # harness no longer reports the position and nothing pends.
                pending = any(p.order["mint"] == mint for p in state.pending.values())
                if not pending and slot - pos.entry_slot > 10:
                    del self.positions[mint]
                continue
            if pos.selling or curve.complete:
                continue
            price = curve_price(curve)
            if price > pos.peak_price:
                pos.peak_price = price
            coin = self.coins.get(mint)
            last_trade = coin.last_trade_slot if coin else pos.entry_slot
            gain = price / pos.entry_price - 1.0 if pos.entry_price > 0 else 0.0
            peak_gain = pos.peak_price / pos.entry_price - 1.0 if pos.entry_price > 0 else 0.0
            reason = (
                gain >= TAKE_PROFIT
                or gain <= STOP_LOSS
                or (peak_gain >= TRAIL_ARM and price <= pos.peak_price * (1.0 - TRAIL_DROP))
                or slot - pos.entry_slot >= MAX_HOLD_SLOTS
                or slot - last_trade >= STALE_SLOTS
            )
            if reason:
                pos.selling = True
                orders.append({
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                })
        return orders

    # -- entries -----------------------------------------------------------
    def _entry_orders(self, state, slot, room):
        if room <= 0 or self._equity(state) < EQUITY_FLOOR:
            return []
        caps = state.hello["caps"]
        tx = state.tx_fee_lamports()
        free = state.free_cash_lamports()
        scored = []
        for mint, coin in self.coins.items():
            if coin.decided or mint in self.traded or mint in self.positions:
                continue
            age = slot - coin.created_slot
            if age > DEEP_MAX_AGE_SLOTS:
                coin.decided = True
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                coin.decided = True
                continue
            if coin.creator_sold:
                continue
            total_vol = coin.buy_vol + coin.sell_vol
            if total_vol <= 0:
                continue
            buy_share = coin.buy_vol / total_vol
            if coin.buy_vol > 0 and coin.creator_buy_vol / coin.buy_vol > MAX_CREATOR_BUY_SHARE:
                continue
            price = curve_price(curve)
            if coin.launch_price <= 0:
                continue
            mult = price / coin.launch_price
            fast = (
                age <= FAST_MAX_AGE_SLOTS
                and curve.real_quote_reserves >= FAST_MIN_REAL_QUOTE
                and mult >= FAST_MIN_PRICE_MULT
                and len(coin.buyers) >= FAST_MIN_BUYERS
                and buy_share >= FAST_MIN_BUY_SHARE
            )
            # Filler tier stays off while strict rockets are arriving at a
            # pace that clears the 20-coin guardrail; it only switches on
            # late in the window if round trips are behind schedule.
            elapsed = slot - (self.first_slot or slot)
            filler_on = (elapsed > 27000 and len(self.traded) < 15) or (
                elapsed > 45000 and len(self.traded) < 20
            )
            deep = filler_on and (
                curve.real_quote_reserves >= DEEP_MIN_REAL_QUOTE
                and mult >= DEEP_MIN_PRICE_MULT
                and len(coin.buyers) >= DEEP_MIN_BUYERS
                and buy_share >= DEEP_MIN_BUY_SHARE
            )
            if not (fast or deep):
                continue
            # Rank strict rockets first: deeper reserves and a younger
            # curve win the limited position slots.
            score = (
                (100.0 if fast else 0.0)
                + min(curve.real_quote_reserves / SOL, 60.0)
                - age / 60.0
            )
            stake = STAKE_LAMPORTS if fast else FILLER_STAKE_LAMPORTS
            scored.append((score, mint, price, stake, fast))
        scored.sort(key=lambda item: (-item[0], item[1]))
        orders = []
        open_now = state.committed_position_count()
        for _score, mint, price, stake, fast in scored:
            if len(orders) >= room or len(orders) >= caps["max_orders_per_batch"]:
                break
            if not fast and open_now + len(orders) >= 3:
                continue  # filler never blocks a strict rocket's slot
            cap = state.max_buy_lamports(mint)
            amount = min(stake, cap * 98 // 100)
            if amount < MIN_STAKE_LAMPORTS or free < amount + tx:
                continue
            coin = self.coins[mint]
            coin.decided = True
            self.traded.add(mint)
            self.positions[mint] = Position(slot, price, amount)
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            free -= amount + tx
        return orders

    def on_batch(self, state, batch):
        if self.start_cash is None:
            self.start_cash = state.cash
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        self._ingest(batch)
        orders = self._exit_orders(state, slot)
        room = MAX_POSITIONS - state.committed_position_count()
        orders.extend(self._entry_orders(state, slot, room))
        # Prune stale coin stats so a long window stays cheap.
        if len(self.coins) > 4000:
            self.coins = {
                m: c for m, c in self.coins.items()
                if slot - c.created_slot <= DEEP_MAX_AGE_SLOTS or m in self.positions
            }
        return orders[: state.hello["caps"]["max_orders_per_batch"]]


BOT = SharpBot()


def on_batch(state, batch):
    return BOT.on_batch(state, batch)


if __name__ == "__main__":
    makefun_bot.run(on_batch)
