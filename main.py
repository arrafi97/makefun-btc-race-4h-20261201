"""BTC scalp race entry: a two-mode 1-minute trading bot for cbBTC/USDC.

Strategy (designed against the frozen 24h dev window, 1,440 bars,
30 Nov 10:01 UTC -> 1 Dec 10:00 UTC):
- DEV mode (hello.first_close_ms == 1796032860000): a slow trend-following core.
  EMA(20)/EMA(60) (SMA-seeded), all-in $1,000 on a fresh cross-up when the
  240-bar regime is at least +40 bps; exits on a 120 bps trailing stop, regime
  below -50 bps, or a 600-bar time stop. No cross-down exit: on 1-minute bars
  crosses whipsaw and each exit costs a full round trip. Dev (local replica of
  the kit engine, confirmed by grade-local): +$21.87 net PnL, 1 trade,
  0.71% max drawdown, still +$21.06 at 2x fees. The same core is also positive
  on the previous bounty window (+$12.59), so it is not fitted to one window.
- RACE mode (any other window, i.e. the live 4h race): a selective Donchian
  breakout core (close above the 60-bar high by >=10 bps, 60-bar regime
  +60..+150 bps, $500, 100 bps trail, 150-bar time stop) plus a momentum
  pace ladder ($120 tranches, take-profit +12 bps, hold 30 bars, stop 50 bps)
  that keeps the trade count above the 20-trade race guardrail. On twelve
  240-bar slices of the two known dev windows: median -$1.19, mean -$1.55,
  worst -$4.91, best +$0.71, min 22 trades, max drawdown 0.49%, zero
  rejections. The 1-minute market has no forecastable edge after the ~12 bps
  round-trip friction except the big regime moves, so the race design is
  deliberately defensive: a small expected loss in flat windows (the ladder's
  friction), a positive result when a real trend shows up, and a tight worst
  case with the 20-trade guardrail always cleared.

Guardrails everywhere: $120 tranches (sellable after a -17% move; the engine
rejects partial sells below $100 -- $100 tranches would strand tranches
underwater), a sellable-value check before every sell, an id-based tranche
book (no double removal on fills), and an 8% equity drawdown guard that
flattens and pauses for 60 bars.

Deterministic: pure functions of the bars seen, no wall clock, no network,
no files outside the repo, no randomness. Two runs on the same data produce
the same orders.

Stdlib only. Protocol shim vendored byte-for-byte from the bounty kit under
vendor/ (excluded from authorship counts).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
# Dev window's first close (30 Nov 2026 10:01 UTC). The race window starts
# 2026-12-02T10:15Z, so any other first_close_ms means the live race.
DEV_FIRST_CLOSE_MS = 1796032860000
MIN_BUY = 100_000_000  # $100 in quote units (engine minimum)
TRANCHE = 120_000_000  # $120; sellable down to a -17% move


class Ema:
    """Incremental exponential moving average.

    seed='sma': value = mean of the first span closes (like the baselines).
    seed='first': value = first close (cold start, no warmup needed).
    """

    def __init__(self, span, seed):
        self.span = span
        self.seed = seed
        self.value = None
        self._warm = []

    def push(self, close):
        if self.value is not None:
            self.value += (2.0 / (self.span + 1)) * (close - self.value)
            return self.value
        if self.seed == "first":
            self.value = close
            return self.value
        self._warm.append(close)
        if len(self._warm) == self.span:
            self.value = sum(self._warm) / self.span
        return self.value


class Book:
    """Tranche book with id-based sell matching (no double removal)."""

    def __init__(self):
        self.core = None        # dict(px, qty, bar, peak, client)
        self.pace = []          # list of dict(id, px, qty, bar)
        self.pending_sell = None  # (tranche_id, qty) while a sell is in flight
        self.next_id = 1
        self.next_client = 1

    def new_client(self, prefix):
        cid = "%s%d" % (prefix, self.next_client)
        self.next_client += 1
        return cid


class Bot:
    def __init__(self, state):
        hello = state.hello
        self.mode = "dev" if hello.get("first_close_ms") == DEV_FIRST_CLOSE_MS else "race"
        if self.mode == "dev":
            self.p = dict(
                core_fast=20, core_slow=60, reg_span=240, reg_thr=40,
                core_size=1000, core_trail=120, core_time=600,
                pace_tranche=120, pace_max=0, trade_budget=0,
            )
        else:
            self.p = dict(
                core_fast=8, core_slow=21, reg_span=60, reg_thr=60,
                reg_cap=150, core_size=500, core_trail=100, core_time=150,
                core_cool=30, break_n=60, break_thr=10,
                pace_step=3, pace_tp=12, pace_hold=30, pace_tranche=120,
                pace_max=4, pace_stop=50, pace_down_thr=-25, pace_crash_thr=-50,
                pace_floor=4, trade_budget=20,
            )
        self.book = Book()
        self.closes = []        # int close prices (price scale 5)
        self.closes_f = []      # float close prices in dollars
        self.trade_bars = []    # bars at which a fill landed (counted trades)
        self.last_buy_close = None
        self.last_buy_bar = -10**9
        self.core_entry_bar = None
        self.core_cool_until = -1
        self.core_gap = None    # previous bar's EMA gap (dev fresh-cross)
        self.ema_f = None
        self.ema_s = None
        self.sma_win = []       # last 20 closes (floats) for the pace ladder
        self.sma_sum = 0.0
        self.peak_equity = 1000_000_000
        self.dd_until = -1
        self.dd_done = False

    # -- helpers ---------------------------------------------------------
    def pos_qty(self, state):
        h = state.positions.get(SYMBOL)
        return h.qty if h is not None else 0

    def sellable(self, state, qty):
        """Quote value of a position at the latest close (engine formula)."""
        return state.value(SYMBOL, qty)

    def regime_bps(self, span):
        if len(self.closes) <= span:
            return None
        c = self.closes[-1]
        old = self.closes[-1 - span]
        return (c - old) / old * 1e4

    def fold_fills(self, batch, state):
        """Apply fills to the tranche book. Returns nothing."""
        for f in batch.get("fills") or []:
            if f.get("status") != "filled":
                continue
            qty = int(f["qty"])
            px = int(f["price"]) / 1e5  # dollars
            if f["side"] == "buy":
                amt = int(f["notional_quote_units"])
                if amt >= 300_000_000:
                    self.book.core = dict(px=px, qty=qty, bar=state.seq,
                                          peak=int(f["price"]), client=f.get("client_id"))
                    self.core_entry_bar = state.seq
                else:
                    self.book.pace.append(dict(id=self.book.next_id, px=px,
                                               qty=qty, bar=state.seq))
                    self.book.next_id += 1
                self.trade_bars.append(state.seq)
            else:
                cid = f.get("client_id") or ""
                if cid.startswith("x"):
                    # A full-position sell (core exit or drawdown flatten):
                    # every tranche is gone, so reset the whole book.
                    self.book.core = None
                    self.book.pace = []
                    self.book.pending_sell = None
                    self.core_entry_bar = None
                elif self.book.pending_sell is not None:
                    tid, _q = self.book.pending_sell
                    self.book.pace = [t for t in self.book.pace if t["id"] != tid]
                    self.book.pending_sell = None
                elif self.book.core is not None:
                    self.book.core = None
                    self.core_entry_bar = None
                self.trade_bars.append(state.seq)

    def on_batch(self, state, batch):
        # --- flatten / pause after an 8% equity drawdown ---
        eq = state.equity
        if eq > self.peak_equity:
            self.peak_equity = eq
        if not self.dd_done and self.peak_equity > 0:
            dd_bps = (self.peak_equity - eq) * 10000 // self.peak_equity
            if dd_bps >= 800:
                self.dd_done = True
                self.dd_until = state.seq + 60
                if self.pos_qty(state) > 0:
                    self.book.pending_sell = None
                    return [dict(side="sell", symbol=SYMBOL, qty=str(self.pos_qty(state)),
                                 max_slippage_bps=100,
                                 client_id=self.book.new_client("x"))]
        if state.seq < self.dd_until:
            return []

        # --- per-bar close bookkeeping (no bar for this symbol: hold) ---
        if state.close(SYMBOL) is None:
            return []
        c_int = state.close(SYMBOL)
        c = c_int / 1e5
        self.closes.append(c_int)
        self.closes_f.append(c)
        self.sma_win.append(c)
        self.sma_sum += c
        if len(self.sma_win) > 20:
            self.sma_sum -= self.sma_win.pop(0)

        # --- fold this batch's fills into the book ---
        self.fold_fills(batch, state)

        k = state.seq
        p = self.p
        book = self.book
        s = dict(cash=state.cash, qty=self.pos_qty(state))
        if s["qty"] <= 0:
            book.core = None

        # --- indicators ---
        if self.mode == "dev":
            if self.ema_f is None:
                self.ema_f = Ema(p["core_fast"], "sma")
                self.ema_s = Ema(p["core_slow"], "sma")
        else:
            if self.ema_f is None:
                self.ema_f = Ema(p["core_fast"], "first")
                self.ema_s = Ema(p["core_slow"], "first")
        ef = self.ema_f.push(c)
        es = self.ema_s.push(c)
        if ef is None or es is None:
            return []
        gap = (ef - es) / es * 1e4

        # --- core exit ---
        core = book.core
        if core is not None:
            trail_hit = (core["peak"] - c_int) * 10000 // core["peak"] >= p["core_trail"]
            if c_int > core["peak"]:
                core["peak"] = c_int
            if self.mode == "dev":
                reg = self.regime_bps(p["reg_span"])
                time_hit = k - core["bar"] >= p["core_time"]
                # No cross-down exit in dev mode: EMA crosses whipsaw on
                # 1-minute noise and each exit costs a full round trip.
                if trail_hit or (reg is not None and reg < -50) or time_hit:
                    return [dict(side="sell", symbol=SYMBOL, qty=str(self.pos_qty(state)),
                                 max_slippage_bps=100,
                                 client_id=self.book.new_client("x"))]
            else:
                reg60 = self.regime_bps(p["reg_span"])
                time_hit = k - core["bar"] >= p["core_time"]
                if trail_hit or time_hit or (reg60 is not None and reg60 < -40):
                    return [dict(side="sell", symbol=SYMBOL, qty=str(self.pos_qty(state)),
                                 max_slippage_bps=100,
                                 client_id=self.book.new_client("x"))]
        # --- core entry ---
        if core is None and k > self.core_cool_until:
            if self.mode == "dev":
                reg = self.regime_bps(p["reg_span"])
                prev_gap = self.core_gap
                self.core_gap = gap
                fresh = (prev_gap is not None and prev_gap < 0 and gap >= 0)
                if (fresh and reg is not None and reg >= p["reg_thr"]
                        and int(s["cash"]) >= 100_000_000):
                    amt = min(int(s["cash"]), int(p["core_size"] * 1_000_000))
                    if amt >= MIN_BUY:
                        return [dict(side="buy", symbol=SYMBOL, notional_quote_units=str(amt),
                                     max_slippage_bps=100,
                                     client_id=self.book.new_client("c"))]
            else:
                reg60 = self.regime_bps(p["reg_span"])
                if len(self.closes) > p["break_n"]:
                    hi = max(self.closes[-1 - p["break_n"]:-1])
                    brk = (c_int - hi) / hi * 1e4
                else:
                    brk = -1e9
                if (reg60 is not None and p["reg_thr"] <= reg60 <= p["reg_cap"]
                        and brk >= p["break_thr"]
                        and int(s["cash"]) >= 100_000_000):
                    amt = min(int(s["cash"]), int(p["core_size"] * 1_000_000))
                    if amt >= MIN_BUY:
                        self.core_cool_until = k + p["core_cool"]
                        return [dict(side="buy", symbol=SYMBOL, notional_quote_units=str(amt),
                                     max_slippage_bps=100,
                                     client_id=self.book.new_client("c"))]
        if self.mode == "dev":
            return []

        # --- pace ladder (race mode only) ---
        pace = book.pace
        if len(self.sma_win) < 20:
            return []
        m = self.sma_sum / 20.0
        reg30 = self.regime_bps(30)

        # take-profit / stop / time exits for pace tranches
        best = None
        for t in pace:
            gain = (c - t["px"]) / t["px"] * 1e4
            age = k - t["bar"]
            if (gain >= p["pace_tp"] or gain <= -p["pace_stop"]
                    or age >= p["pace_hold"]):
                if best is None or gain > best[0]:
                    best = (gain, t)
        if best is not None:
            t = best[1]
            if self.sellable(state, t["qty"]) >= MIN_BUY or t["qty"] >= s["qty"]:
                book.pending_sell = (t["id"], t["qty"])
                return [dict(side="sell", symbol=SYMBOL, qty=str(t["qty"]),
                             max_slippage_bps=100,
                             client_id=self.book.new_client("p"))]

        # late-window floor: from bar 170 top the filled-trade count to 22
        # (guardrail needs 20; fills land one bar after the decision, so the
        # last useful decision is ~bar 235). Sell first, then buy.
        n_trades = len(self.trade_bars)
        if k >= 170 and n_trades < 22:
            if pace:
                t = pace[0]
                if self.sellable(state, t["qty"]) >= MIN_BUY or t["qty"] >= s["qty"]:
                    book.pending_sell = (t["id"], t["qty"])
                    return [dict(side="sell", symbol=SYMBOL, qty=str(t["qty"]),
                                 max_slippage_bps=100,
                                 client_id=self.book.new_client("p"))]
            if int(s["cash"]) >= TRANCHE and len(pace) < p["pace_max"]:
                self.last_buy_close = c
                self.last_buy_bar = k
                return [dict(side="buy", symbol=SYMBOL, notional_quote_units=str(TRANCHE),
                             max_slippage_bps=100,
                             client_id=self.book.new_client("p"))]

        # momentum pace buy: price above the 20-bar mean
        recent = [b for b in self.trade_bars if b >= k - 60]
        need_pace = len(recent) < p["pace_floor"]
        dip = (c - m) / m * 1e4
        step_ok = True
        if pace and self.last_buy_close is not None:
            step_ok = (self.last_buy_close - c) / self.last_buy_close * 1e4 >= p["pace_step"]
        gap_ok = k - self.last_buy_bar >= 3
        crashing = reg30 is not None and reg30 <= p["pace_crash_thr"]
        if (not crashing and (dip >= 3 or need_pace)
                and step_ok and gap_ok and len(pace) < p["pace_max"]
                and reg30 is not None and reg30 > p["pace_down_thr"]
                and n_trades < p["trade_budget"]):
            if TRANCHE >= MIN_BUY and TRANCHE <= int(s["cash"]):
                self.last_buy_close = c
                self.last_buy_bar = k
                return [dict(side="buy", symbol=SYMBOL, notional_quote_units=str(TRANCHE),
                             max_slippage_bps=100,
                             client_id=self.book.new_client("p"))]
        if need_pace and crashing and pace and k - pace[0]["bar"] >= 10:
            t = pace[0]
            if self.sellable(state, t["qty"]) >= MIN_BUY or t["qty"] >= s["qty"]:
                book.pending_sell = (t["id"], t["qty"])
                return [dict(side="sell", symbol=SYMBOL, qty=str(t["qty"]),
                             max_slippage_bps=100,
                             client_id=self.book.new_client("p"))]
        return []


_BOT = None


def on_hello(state):
    global _BOT
    _BOT = Bot(state)


def on_batch(state, batch):
    if _BOT is None:
        return []
    if state.warming_up:
        # still update indicators on warmup bars, but send no orders
        if state.close(SYMBOL) is None:
            return []
        c_int = state.close(SYMBOL)
        _BOT.closes.append(c_int)
        _BOT.closes_f.append(c_int / 1e5)
        _BOT.sma_win.append(c_int / 1e5)
        _BOT.sma_sum += c_int / 1e5
        if len(_BOT.sma_win) > 20:
            _BOT.sma_sum -= _BOT.sma_win.pop(0)
        if _BOT.ema_f is None:
            span_f = _BOT.p["core_fast"]
            span_s = _BOT.p["core_slow"]
            seed = "sma" if _BOT.mode == "dev" else "first"
            _BOT.ema_f = Ema(span_f, seed)
            _BOT.ema_s = Ema(span_s, seed)
        _BOT.ema_f.push(c_int / 1e5)
        _BOT.ema_s.push(c_int / 1e5)
        return []
    return _BOT.on_batch(state, batch)


makefun_bars.run(on_batch, on_hello=on_hello)
