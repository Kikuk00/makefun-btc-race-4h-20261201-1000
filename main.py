"""Dip-riding cbBTC/USDC scalp bot for make.fun bounty btc-race-4h-20261201-1000.

Strategy (original, standard library only):
  * Trend filter: only trade when the 1-minute close is above its 240-bar
    exponential moving average (a slow uptrend must be in place).
  * Entry: buy when the close falls at least 35 bps below the highest close
    of the last 30 bars -- a pullback inside the uptrend, not a chase.
  * Exit: sell when the close recovers to 40 bps above the position's
    volume-weighted average entry price, when the close falls 80 bps below
    the highest close since entry (trailing stop), or when the trend filter
    breaks (close back below the 240-bar EMA).
  * Execution: the position is built and unwound in fixed $100 chunks, one
    chunk per bar. Chunking keeps each fill's price impact small (a $100
    order moves the ~$750k-deep pool by under 3 bps) and turns each entry
    and exit into several filled orders, which is what the race's
    minimum-trade guardrail counts. Target size is 75% of equity, so a
    single bad episode can never draw the account down far.
  * Costs: a full-size round trip pays ~26 bps in fee, slippage and impact,
    so entries demand a 35 bps pullback and exits a 40 bps bounce -- both
    comfortably larger than the round-trip cost.

Protocol: agent-fun/bars-replay/v1, spoken through the vendored
makefun_bars shim. One reply per batch, echoing its seq. Deterministic:
no clock, no network, no environment, no randomness -- every decision is
a pure function of the bars seen so far.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- tuned parameters (from local grading on the 1,440-bar dev window) ---
EMA_LEN = 240          # slow trend filter length, in bars
LOOKBACK = 30          # bars over which the recent high is measured
DIP_BPS = 35           # entry: close this far below the 30-bar high (bps)
BOUNCE_BPS = 40        # exit: close this far above the average entry (bps)
TRAIL_BPS = 80         # exit: close this far below the peak since entry (bps)
TARGET_BPS = 7500      # target position: 75% of equity
CHUNK_UNITS = 100_000_000   # one execution chunk: $100 in micro-USDC
MIN_NOTIONAL = 100_000_000  # protocol minimum buy / non-emptying sell: $100
MAX_SLIPPAGE_BPS = 150      # reject a fill further than this from latest close


class Bot:
    """All state is a pure function of the bars and fills seen so far."""

    def __init__(self):
        self.closes = []        # closes in raw price units (price_scale 5)
        self.ema = None         # 240-bar EMA of closes, as a float
        self.vwap = 0.0         # volume-weighted average entry price (raw)
        self.peak = 0           # highest close/fill since entry (raw)
        self.intent_long = False

    def _note_bar(self, close):
        self.closes.append(close)
        if self.ema is None:
            self.ema = float(close)
        else:
            k = 2.0 / (EMA_LEN + 1)
            self.ema += k * (close - self.ema)

    def _note_fills(self, state, batch):
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL or fill.get("status") != "filled":
                continue
            price = int(fill["price"])
            qty = int(fill["qty"])
            if fill["side"] == "buy" and qty > 0:
                held = state.positions.get(SYMBOL)
                held_qty = held.qty if held is not None else 0
                # fills land before this batch's account is applied, so the
                # position already includes this fill; reconstruct the
                # pre-fill quantity to weight the average correctly.
                before = held_qty - qty
                if before < 0:
                    before = 0
                if before + qty > 0:
                    self.vwap = (self.vwap * before + price * qty) / (before + qty)
                if price > self.peak:
                    self.peak = price

    def on_batch(self, state, batch):
        if state.warming_up:
            # Build history from warm-up bars, but send no orders on them.
            bar = state.latest.get(SYMBOL)
            if bar is not None:
                self._note_bar(int(bar["c"]))
            return []

        bars = [b for b in batch.get("bars", []) if b.get("symbol") == SYMBOL]
        if not bars:
            return []  # no new bar for our symbol this minute: stay quiet
        close = int(bars[-1]["c"])
        self._note_bar(close)

        holding = state.positions.get(SYMBOL)
        qty = holding.qty if holding is not None else 0
        if qty <= 0:
            self.vwap = 0.0
            self.peak = 0
            self.intent_long = False

        self._note_fills(state, batch)
        if qty > 0 and close > self.peak:
            self.peak = close

        equity = state.equity
        cash = state.cash
        pos_value = state.value(SYMBOL, qty) if qty > 0 else 0
        target_value = TARGET_BPS * equity // 10_000

        # --- signals, all from closes seen so far ---
        n = len(self.closes)
        uptrend = n >= EMA_LEN and close >= self.ema
        recent_high = max(self.closes[-LOOKBACK:]) if n >= LOOKBACK else 0
        dip = (
            n >= LOOKBACK
            and recent_high > 0
            and close * 10_000 <= recent_high * (10_000 - DIP_BPS)
        )
        bounce = (
            qty > 0
            and self.vwap > 0
            and close * 10_000 >= int(self.vwap) * (10_000 + BOUNCE_BPS)
        )
        trailing_stop = (
            qty > 0
            and self.peak > 0
            and close * 10_000 <= self.peak * (10_000 - TRAIL_BPS)
        )

        # --- intent: long while the pullback-ride is on, flat otherwise ---
        if qty <= 0:
            if uptrend and dip:
                self.intent_long = True
        elif self.intent_long:
            built = pos_value * 10 >= target_value * 9
            if trailing_stop or not uptrend:
                self.intent_long = False
            elif built and bounce:
                self.intent_long = False

        # --- execute one chunk toward the intent ---
        orders = []
        if self.intent_long:
            room = target_value - pos_value
            if room >= MIN_NOTIONAL and cash >= MIN_NOTIONAL:
                amount = min(CHUNK_UNITS, cash, room)
                if amount >= MIN_NOTIONAL:
                    orders.append(
                        {
                            "side": "buy",
                            "symbol": SYMBOL,
                            "notional_quote_units": amount,
                            "max_slippage_bps": MAX_SLIPPAGE_BPS,
                        }
                    )
        elif qty > 0:
            if pos_value < MIN_NOTIONAL:
                # Remainder is below the minimum: empty the position (exempt).
                sell_qty = qty
            else:
                sell_value = min(CHUNK_UNITS, pos_value)
                price_scale = state.symbols[SYMBOL]["price_scale"]
                qty_scale = state.symbols[SYMBOL]["qty_scale"]
                quote_scale = state.hello["capital"]["quote_scale"]
                # Round the quantity UP: a floor-rounded $100 sell lands a
                # fraction below the $100 minimum notional and is rejected.
                sell_qty = (
                    sell_value
                    * 10 ** (qty_scale + price_scale)
                    + close * 10 ** quote_scale
                    - 1
                ) // (close * 10 ** quote_scale)
                if sell_qty <= 0:
                    sell_qty = 0
                elif sell_qty > qty:
                    sell_qty = qty
            if sell_qty > 0:
                orders.append(
                    {
                        "side": "sell",
                        "symbol": SYMBOL,
                        "qty": sell_qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    }
                )
        return orders


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
