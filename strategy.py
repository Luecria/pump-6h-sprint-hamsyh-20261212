"""Deterministic, event-driven conservative momentum strategy."""

# Final tuning sweep: 85 cached-event coordinate/neighbor runs from two seeds;
# selected a neighborhood-robust winner. Final CLI backtest: +0.075665452 SOL,
# 40 round trips, 100 fills, 0.568146% maximum drawdown.

MAX_AGE_SLOTS = 550
ALLOW_UNKNOWN_CREATED_SLOT = False
MAX_ENTRIES_PER_MINT = 2
MIN_TRADES = 16
CREATE_PRICE_MULTIPLIER = 1.02
MOMENTUM_MULTIPLIER = 1.03
MOMENTUM_LOOKBACK = 11
MIN_POINTS_ABOVE_BASE = 7
RANGE_LOOKBACK = 24
MAX_RANGE_RATIO = 0.42
HISTORY_LIMIT = 64
TAPE_LIMIT = 64
FLOW_WINDOW_SLOTS = 20
MIN_BUYS = 4
MIN_NET_BUY_LAMPORTS = 18_000_000_000
BUY_LAMPORTS = 60_000_000
MIN_BUY_LAMPORTS = 10_000_000
RESERVE_CAP_BPS = 100
CASH_BUFFER_LAMPORTS = 750_000_000
MAX_OPEN_POSITIONS = 5
TAKE_PROFIT_MULTIPLIER = 1.15
STOP_LOSS_MULTIPLIER = 0.93
TRAILING_STOP_MULTIPLIER = 0.90
MAX_HELD_BATCHES = 60
SLIPPAGE_BPS = 500
CURVE_FEE_BPS = 125
BPS = 10_000


def price_of(curve):
    return (curve.virtual_quote_reserves / curve.virtual_token_reserves
            if curve.virtual_token_reserves > 0 else 0.0)


class MomentumStrategy:
    def __init__(self):
        self.created = {}
        self.create_prices = {}
        self.history = {}
        self.tape = {}
        self.entry_counts = {}
        self.peaks = {}
        self.held_batches = {}

    def on_hello(self, state):
        self.__init__()

    def on_done(self, state, done):
        pass

    def on_batch(self, state, batch):
        touched = set()
        for event in batch["events"]:
            mint = event["mint"]
            kind = event["event"]
            if kind == "CreateEvent":
                self.created[mint] = int(event["slot"])
                tokens = int(event["virtual_token_reserves"])
                self.create_prices[mint] = (
                    int(event["virtual_quote_reserves"]) / tokens if tokens > 0 else 0.0)
            elif kind == "TradeEvent":
                touched.add(mint)
                tokens = int(event["virtual_token_reserves"])
                history = self.history.setdefault(mint, [])
                history.append(int(event["virtual_quote_reserves"]) / tokens
                               if tokens > 0 else 0.0)
                del history[:-HISTORY_LIMIT]
                tape = self.tape.setdefault(mint, [])
                tape.append((int(event["slot"]), event["is_buy"],
                             int(event["sol_amount"])))
                del tape[:-TAPE_LIMIT]

        pending_buys = set()
        pending_sells = set()
        for key in sorted(state.pending):
            order = state.pending[key].order
            (pending_buys if order["side"] == "buy" else pending_sells).add(order["mint"])

        for mint in sorted(self.held_batches):
            if mint not in state.positions:
                self.held_batches.pop(mint)
                self.peaks.pop(mint, None)

        orders = []
        order_cap = int(state.hello["caps"]["max_orders_per_batch"])
        for mint in sorted(state.positions):
            position = state.positions[mint]
            if position.token_amount <= 0:
                continue
            held = self.held_batches.get(mint, 0) + 1
            self.held_batches[mint] = held
            curve = state.curves.get(mint)
            if curve is None:
                continue
            price = price_of(curve)
            entry = position.cost_lamports / position.token_amount
            peak = max(self.peaks.get(mint, price), price)
            self.peaks[mint] = peak
            if (curve.complete or mint in pending_sells or price <= 0
                    or len(orders) >= order_cap):
                continue
            if (price >= TAKE_PROFIT_MULTIPLIER * entry
                    or price <= STOP_LOSS_MULTIPLIER * entry
                    or price <= TRAILING_STOP_MULTIPLIER * peak
                    or held >= MAX_HELD_BATCHES):
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": int(position.token_amount),
                               "max_slippage_bps": SLIPPAGE_BPS})

        free_cash = state.free_cash_lamports() - len(orders) * state.tx_fee_lamports()
        committed = state.committed_position_count()
        position_cap = min(MAX_OPEN_POSITIONS,
                           int(state.hello["caps"]["max_open_positions"]))
        for mint in sorted(touched):
            if len(orders) >= order_cap or committed >= position_cap:
                break
            curve = state.curves.get(mint)
            created = self.created.get(mint)
            if (curve is None or curve.complete
                    or (not ALLOW_UNKNOWN_CREATED_SLOT and created is None)
                    or (created is not None and state.slot - created > MAX_AGE_SLOTS)
                    or self.entry_counts.get(mint, 0) >= MAX_ENTRIES_PER_MINT
                    or mint in state.positions
                    or mint in pending_buys or mint in pending_sells
                    or curve.trades < MIN_TRADES):
                continue
            price = price_of(curve)
            history = self.history.get(mint, [])
            create_price = self.create_prices.get(mint, history[0] if history else 0)
            if price <= 0 or create_price <= 0 or len(history) < MOMENTUM_LOOKBACK:
                continue
            baseline = history[-MOMENTUM_LOOKBACK]
            if (price < CREATE_PRICE_MULTIPLIER * create_price
                    or price < MOMENTUM_MULTIPLIER * baseline
                    or sum(p > baseline for p in history[-10:]) < MIN_POINTS_ABOVE_BASE):
                continue
            window = history[-RANGE_LOOKBACK:]
            if (max(window) - min(window)) / price > MAX_RANGE_RATIO:
                continue
            tape = [t for t in self.tape.get(mint, [])
                    if t[0] > state.slot - FLOW_WINDOW_SLOTS]
            if (not tape or not tape[-1][1]
                    or sum(t[1] for t in tape) < MIN_BUYS
                    or sum(t[2] if t[1] else -t[2] for t in tape) < MIN_NET_BUY_LAMPORTS):
                continue
            amount = min(BUY_LAMPORTS, int(state.max_buy_lamports(mint)),
                         curve.real_quote_reserves * RESERVE_CAP_BPS // BPS)
            # quote_lamports includes the curve fee; do not add it a second time.
            if (amount < MIN_BUY_LAMPORTS
                    or free_cash - amount - state.tx_fee_lamports() < CASH_BUFFER_LAMPORTS):
                continue
            orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                           "max_slippage_bps": SLIPPAGE_BPS})
            self.entry_counts[mint] = self.entry_counts.get(mint, 0) + 1
            committed += 1
            free_cash -= amount + state.tx_fee_lamports()
        return orders


def create_strategy():
    return MomentumStrategy()


_shared = create_strategy()


def on_hello(state):
    return _shared.on_hello(state)


def on_batch(state, batch):
    return _shared.on_batch(state, batch)


def on_done(state, done):
    return _shared.on_done(state, done)
