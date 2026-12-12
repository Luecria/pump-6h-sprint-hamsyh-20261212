"""Offline slot-batched, two-slot-latency simulator (standard library only)."""

import gzip
import json
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from strategy import create_strategy

DEFAULT_DATASET = Path(
    "/home/hatch/workspace/makefun/kits/"
    "u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3-kit/"
    "u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3-kit/dataset/events")
SOL = 1_000_000_000
INITIAL_CASH = 10 * SOL
TX_FEE = 105_000
BPS = 10_000
AFTER_CURVE_FEE = 9_875
LATENCY_SLOTS = 2


class FakeState:
    def __init__(self):
        self.hello = {
            "capital": {"lamports": str(INITIAL_CASH)},
            "caps": {"max_open_positions": 5, "max_order_bps_of_real_reserve": 100,
                     "max_orders_per_batch": 16},
            "fees": {"base_fee_lamports": "5000", "priority_fee_lamports": "100000",
                     "curve_fee_bps": 125},
        }
        self.slot = -1
        self.cash = INITIAL_CASH
        self.curves = {}
        self.positions = {}
        self.pending = {}

    def free_cash_lamports(self):
        # Fees are already charged on send; only buy principal remains reserved.
        return self.cash - sum(int(self.pending[k].order["quote_lamports"])
                               for k in sorted(self.pending)
                               if self.pending[k].order["side"] == "buy")

    def tx_fee_lamports(self):
        return TX_FEE

    def max_buy_lamports(self, mint):
        curve = self.curves.get(mint)
        return (curve.real_quote_reserves * 100 // BPS
                if curve is not None and not curve.complete else 0)

    def committed_position_count(self):
        return len(set(self.positions) | {
            self.pending[k].order["mint"] for k in sorted(self.pending)
            if self.pending[k].order["side"] == "buy"})

    def apply_events(self, events):
        for event in events:
            mint = event["mint"]
            kind = event["event"]
            if mint not in self.curves or kind == "CreateEvent":
                self.curves[mint] = SimpleNamespace(
                    created_slot=event["slot"] if kind == "CreateEvent" else None,
                    virtual_token_reserves=0, virtual_quote_reserves=0,
                    real_token_reserves=0, real_quote_reserves=0,
                    trades=0, complete=False)
            curve = self.curves[mint]
            if kind == "CompleteEvent":
                curve.complete = True
            else:
                for field in ("virtual_token_reserves", "virtual_quote_reserves",
                              "real_token_reserves", "real_quote_reserves"):
                    setattr(curve, field, int(event.get(field, 0)))
                if kind == "TradeEvent":
                    curve.trades += 1

    def equity(self):
        value = self.cash
        for mint in sorted(self.positions):
            curve = self.curves[mint]
            if curve.virtual_token_reserves > 0:
                value += (self.positions[mint].token_amount * curve.virtual_quote_reserves
                          // curve.virtual_token_reserves)
        return value


def load_batches(directory):
    paths = sorted(directory.glob("part-*.ndjson.gz"))
    if not paths:
        raise ValueError(f"No part-*.ndjson.gz files in {directory}")
    events = []
    fields = ("event", "mint", "slot", "is_buy", "sol_amount",
              "virtual_token_reserves", "virtual_quote_reserves",
              "real_token_reserves", "real_quote_reserves")
    for path in paths:
        with gzip.open(path, "rt", encoding="utf-8") as source:
            for line in source:
                if line.strip():
                    event = json.loads(line)
                    if event["event"] in ("CreateEvent", "TradeEvent", "CompleteEvent"):
                        events.append({key: event[key] for key in fields if key in event})
    # Python's stable sort preserves sorted-file/line order for equal slots.
    events.sort(key=lambda event: int(event["slot"]))
    batch = []
    slot = None
    for event in events:
        current = int(event["slot"])
        if slot is not None and current != slot:
            yield slot, batch
            batch = []
        slot = current
        batch.append(event)
    if batch:
        yield slot, batch


def backtest(directory):
    state = FakeState()
    strategy = create_strategy()
    strategy.on_hello(state)
    bought = set()
    sold = set()
    traded = set()
    fills = 0
    rejected = 0
    sent = 0
    peak_equity = INITIAL_CASH
    max_drawdown = 0.0

    for seq, (slot, events) in enumerate(load_batches(directory)):
        state.slot = slot
        state.apply_events(events)
        # Numeric send ids preserve decision order, including exits before entries.
        for order_id in sorted(state.pending):
            pending = state.pending[order_id]
            if slot < pending.decided_slot + LATENCY_SLOTS:
                continue
            order = pending.order
            del state.pending[order_id]
            mint = order["mint"]
            curve = state.curves.get(mint)
            if (curve is None or curve.complete or curve.virtual_token_reserves <= 0
                    or curve.virtual_quote_reserves <= 0):
                rejected += 1
                continue
            vt, vq = curve.virtual_token_reserves, curve.virtual_quote_reserves
            if order["side"] == "buy":
                quote = int(order["quote_lamports"])
                effective = quote * AFTER_CURVE_FEE
                tokens = vt * effective // (vq * BPS + effective)
                if (quote > state.cash or quote > state.max_buy_lamports(mint)
                        or tokens <= 0 or tokens > curve.real_token_reserves
                        or (mint not in state.positions and len(state.positions) >= 5)):
                    rejected += 1
                    continue
                state.cash -= quote
                holding = state.positions.setdefault(
                    mint, SimpleNamespace(token_amount=0, cost_lamports=0))
                holding.token_amount += tokens
                holding.cost_lamports += quote
                curve.virtual_token_reserves -= tokens
                curve.real_token_reserves -= tokens
                net_quote = effective // BPS
                curve.virtual_quote_reserves += net_quote
                curve.real_quote_reserves += net_quote
                if quote >= 10_000_000:
                    bought.add(mint)
            else:
                holding = state.positions.get(mint)
                tokens = int(order["token_amount"])
                gross_quote = vq * tokens // (vt + tokens)
                if (holding is None or tokens > holding.token_amount
                        or gross_quote > curve.real_quote_reserves):
                    rejected += 1
                    continue
                quote = gross_quote * AFTER_CURVE_FEE // BPS
                state.cash += quote
                holding.cost_lamports -= holding.cost_lamports * tokens // holding.token_amount
                holding.token_amount -= tokens
                if holding.token_amount == 0:
                    del state.positions[mint]
                curve.virtual_token_reserves += tokens
                curve.real_token_reserves += tokens
                curve.virtual_quote_reserves -= gross_quote
                curve.real_quote_reserves -= gross_quote
                sold.add(mint)
            fills += 1
            traded.add(mint)

        orders = strategy.on_batch(state, {"seq": seq, "slot": slot, "events": events})
        if len(orders) > state.hello["caps"]["max_orders_per_batch"]:
            raise ValueError("Strategy exceeded batch order cap")
        for order in orders:
            sent += 1
            state.cash -= TX_FEE
            state.pending[sent] = SimpleNamespace(order=order, decided_slot=slot)
        equity = state.equity()
        peak_equity = max(peak_equity, equity)
        max_drawdown = max(max_drawdown, (peak_equity - equity) / peak_equity)

    # No invented future batches: pending orders expire, and sent fees remain paid.
    rejected += len(state.pending)
    state.pending.clear()
    flattened = 0
    for mint in sorted(state.positions):
        holding = state.positions[mint]
        curve = state.curves[mint]
        if curve.virtual_token_reserves > 0:
            state.cash += (holding.token_amount * curve.virtual_quote_reserves
                           * AFTER_CURVE_FEE // (curve.virtual_token_reserves * BPS))
        sold.add(mint)
        flattened += 1
    state.positions.clear()
    max_drawdown = max(max_drawdown, (peak_equity - state.cash) / peak_equity)
    strategy.on_done(state, {"final_equity_lamports": state.cash})
    pnl = state.cash - INITIAL_CASH
    print(f"Net PnL: {pnl / SOL:.9f} SOL ({pnl} lamports)")
    print(f"Round-trip coins: {len(bought & sold)}")
    print(f"Fills: {fills} (buys/sells; excludes {flattened} final flattenings)")
    print(f"Distinct mints: {len(traded)}")
    print(f"Max drawdown: {max_drawdown * 100:.6f}%")
    print(f"Final equity: {state.cash / SOL:.9f} SOL ({state.cash} lamports)")
    print(f"Orders sent: {sent}; rejected/expired: {rejected}")


if __name__ == "__main__":
    backtest(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DATASET)
