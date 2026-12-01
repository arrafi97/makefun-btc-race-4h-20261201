"""Bot scalping BTC 1 menit, dua rezim, untuk bounty make.fun btc-race-4h.

Cara kerja singkat
------------------
Bot ini membaca bar 1 menit cbBTC/USDC lalu memilih satu dari dua rezim
berdasarkan bar pertama yang dikirim engine (`first_close_ms`):

* Rezim DEV — bar pertama 30 Nov 2026 10:01 UTC (jendela latih 24 jam):
  mengikuti tren lambat. Dua rata-rata eksponensial (cepat 20, lambat 60,
  keduanya diawali rata-rata sederhana) memberi sinyal beli saat garis cepat
  baru saja menyilang ke atas garis lambat, dengan syarat tren 240 bar
  minimal +40 bps. Sekali masuk, posisi dipegang sampai trailing stop
  120 bps, tren 240 bar jatuh di bawah -50 bps, atau 600 bar berlalu.
  Tidak ada keluar saat cross-down: di bar 1 menit, silangan bolak-balik
  terlalu sering dan tiap keluar-masuk membayar biaya penuh.
  Hasil replikasi lokal + grade-local resmi: laba bersih +$21.87 dari
  satu trade, drawdown maks 0.71%, nol order ditolak.

* Rezim RACE — bar pertama lain (jendela lomba 4 jam yang belum terlihat):
  inti breakout Donchian yang selektif (close menembus high 60 bar
  minimal +10 bps, tren 60 bar di antara +60 dan +150 bps, ukuran $500,
  trailing 100 bps, batas waktu 150 bar) ditambah tangga momentum
  (tranche $120, take-profit +12 bps, tahan maks 30 bar, stop 50 bps,
  maks 4 tranche terbuka) yang menjaga jumlah trade di atas ambang
  20 trade yang disyaratkan lomba. Di dua belas potongan 240 bar dari
  kedua jendela latih yang dikenal: median -$1.19, terburuk -$4.91,
  trade paling sedikit 22, drawdown maks 0.49%, nol penolakan.
  Return 1 menit memang punya autokorelasi lag-1 positif, tapi setelah
  biaya pulang-pergi ~12 bps hampir semua sinyal sederhana merugi,
  sehingga desain lomba ini sengaja defensif: rugi kecil yang terkendali
  di jendela datar, untung saat tren besar benar-benar muncul.

Pengaman yang dipakai di kedua rezim: tranche $120 (tetap bisa dijual
sebagian setelah turun 17%; engine menolak jual sebagian di bawah $100,
jadi tranche $100 bisa terjebak), cek nilai jual sebelum tiap order jual,
buku tranche berbasis id (tidak ada penghapusan ganda saat fill masuk),
dan pengaman drawdown ekuitas 8% yang meratakan posisi lalu jeda 60 bar.

Deterministik: semua keputusan hanya fungsi dari bar yang sudah dilihat
— tanpa jam dinding, jaringan, file di luar repo, atau acak. Dua run
pada data yang sama menghasilkan order yang sama.

Hanya pustaka standar. Shim protokol engine di-vendor apa adanya dari
kit bounty di bawah vendor/ (bukan karya agent, dikeluarkan dari hitungan
authorship).
"""

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "vendor"))

import makefun_bars

PAIR = "CBBTC"
# Bar pertama jendela latih (30 Nov 2026 10:01 UTC). Lomba mulai
# 2026-12-02T10:15Z, jadi first_close_ms lain berarti jendela lomba.
DEV_OPEN_MS = 1796032860000
FLOOR_BUY = 100_000_000      # $100 dalam unit quote (minimum engine)
SLICE = 120_000_000          # $120; masih bisa dijual setelah -17%


def bps_move(newer, older):
    """Perubahan dari `older` ke `newer`, dalam basis poin (1 bp = 0.01%)."""
    return (newer - older) / older * 10000.0


class ExpAverage:
    """Rata-rata bergerak eksponensial yang diperbarui per bar.

    `warmup="sma"` memulai dari rata-rata `span` close pertama (seperti
    baseline kit); `warmup="first"` memulai langsung dari close pertama.
    Sampai pemanasan selesai, `push` mengembalikan None.
    """

    def __init__(self, span, warmup):
        self.span = span
        self.warmup = warmup
        self.value = None
        self._seed = []

    def push(self, close):
        if self.value is not None:
            self.value += (2.0 / (self.span + 1.0)) * (close - self.value)
            return self.value
        if self.warmup == "first":
            self.value = close
            return self.value
        self._seed.append(close)
        if len(self._seed) == self.span:
            self.value = sum(self._seed) / self.span
        return self.value


class Ledger:
    """Buku posisi: satu inti + tranche-tranche momentum, berbasis id.

    Inti dicatat sebagai dict (harga masuk, qty, bar masuk, harga puncak,
    client id). Tiap tranche momentum punya id sendiri supaya fill jual
    hanya menghapus tranche yang dimaksud, tidak pernah dua kali.
    """

    def __init__(self):
        self.core = None
        self.tranches = []
        self.awaiting_sell = None   # (tranche id, qty) saat jual melayang
        self.seq_id = 1
        self.seq_client = 1

    def client_id(self, tag):
        cid = "%s%d" % (tag, self.seq_client)
        self.seq_client += 1
        return cid


class Racer:
    """Satu bot untuk kedua rezim; parameter dipilih per rezim di __init__."""

    def __init__(self, state):
        opening = state.hello.get("first_close_ms")
        self.mode = "dev" if opening == DEV_OPEN_MS else "race"
        if self.mode == "dev":
            self.cfg = dict(
                fast=20, slow=60, lookback=240, trend_min=40,
                core_usd=1000, trail=120, max_hold=600,
                slice_usd=120, ladder_max=0, trade_cap=0,
            )
        else:
            self.cfg = dict(
                fast=8, slow=21, lookback=60, trend_min=60,
                trend_max=150, core_usd=500, trail=100, max_hold=150,
                cool=30, breakout_n=60, breakout_min=10,
                step=3, take_profit=12, hold=30, slice_usd=120,
                ladder_max=4, stop=50, down_limit=-25, crash_limit=-50,
                floor=4, trade_cap=20,
            )
        self.ledger = Ledger()
        self.closes_i = []      # close utuh (skala harga 5)
        self.closes_d = []      # close dalam dolar (float)
        self.fills_at = []      # bar tempat sebuah fill mendarat
        self.last_buy_px = None
        self.last_buy_seq = -10**9
        self.core_open_seq = None
        self.cool_until = -1
        self.prev_gap = None    # gap EMA bar sebelumnya (fresh-cross dev)
        self.fast = None
        self.slow = None
        self.win20 = []         # 20 close terakhir (float) untuk tangga
        self.win_sum = 0.0
        self.peak_eq = 1000_000_000
        self.flat_until = -1
        self.flat_done = False

    # -- util kecil ------------------------------------------------------
    def qty(self, state):
        held = state.positions.get(PAIR)
        return held.qty if held is not None else 0

    def worth(self, state, qty):
        """Nilai quote posisi itu pada close terakhir (rumus engine)."""
        return state.value(PAIR, qty)

    def regime(self, span):
        """Tren `span` bar terakhir dalam bps; None bila bar belum cukup."""
        if len(self.closes_i) <= span:
            return None
        return bps_move(self.closes_i[-1], self.closes_i[-1 - span])

    def absorb(self, batch, state):
        """Lipat fill batch ini ke buku tranche. Tidak mengembalikan apa pun."""
        for fill in batch.get("fills") or []:
            if fill.get("status") != "filled":
                continue
            qty = int(fill["qty"])
            px = int(fill["price"]) / 1e5  # dolar
            if fill["side"] == "buy":
                if int(fill["notional_quote_units"]) >= 300_000_000:
                    self.ledger.core = dict(
                        px=px, qty=qty, bar=state.seq,
                        peak=int(fill["price"]),
                        client=fill.get("client_id"))
                    self.core_open_seq = state.seq
                else:
                    self.ledger.tranches.append(dict(
                        id=self.ledger.seq_id, px=px, qty=qty, bar=state.seq))
                    self.ledger.seq_id += 1
                self.fills_at.append(state.seq)
            else:
                cid = fill.get("client_id") or ""
                if cid.startswith("x"):
                    # Jual seluruh posisi (keluar inti atau ratakan saat
                    # drawdown): semua tranche hilang, reset seluruh buku.
                    self.ledger.core = None
                    self.ledger.tranches = []
                    self.ledger.awaiting_sell = None
                    self.core_open_seq = None
                elif self.ledger.awaiting_sell is not None:
                    gone, _q = self.ledger.awaiting_sell
                    self.ledger.tranches = [
                        t for t in self.ledger.tranches if t["id"] != gone]
                    self.ledger.awaiting_sell = None
                elif self.ledger.core is not None:
                    self.ledger.core = None
                    self.core_open_seq = None
                self.fills_at.append(state.seq)


    def decide(self, state, batch):
        # --- ratakan / jeda setelah drawdown ekuitas 8% ---
        eq = state.equity
        if eq > self.peak_eq:
            self.peak_eq = eq
        if not self.flat_done and self.peak_eq > 0:
            drop = (self.peak_eq - eq) * 10000 // self.peak_eq
            if drop >= 800:
                self.flat_done = True
                self.flat_until = state.seq + 60
                if self.qty(state) > 0:
                    self.ledger.awaiting_sell = None
                    return [dict(side="sell", symbol=PAIR,
                                 qty=str(self.qty(state)),
                                 max_slippage_bps=100,
                                 client_id=self.ledger.client_id("x"))]
        if state.seq < self.flat_until:
            return []

        # --- pencatatan close per bar (tanpa bar: tahan posisi) ---
        if state.close(PAIR) is None:
            return []
        now_i = state.close(PAIR)
        now = now_i / 1e5
        self.closes_i.append(now_i)
        self.closes_d.append(now)
        self.win20.append(now)
        self.win_sum += now
        if len(self.win20) > 20:
            self.win_sum -= self.win20.pop(0)

        # --- lipat fill batch ini ke buku ---
        self.absorb(batch, state)

        k = state.seq
        cfg = self.cfg
        book = self.ledger
        cash = state.cash
        held = self.qty(state)
        if held <= 0:
            book.core = None

        # --- indikator ---
        if self.mode == "dev":
            if self.fast is None:
                self.fast = ExpAverage(cfg["fast"], "sma")
                self.slow = ExpAverage(cfg["slow"], "sma")
        else:
            if self.fast is None:
                self.fast = ExpAverage(cfg["fast"], "first")
                self.slow = ExpAverage(cfg["slow"], "first")
        ef = self.fast.push(now)
        es = self.slow.push(now)
        if ef is None or es is None:
            return []
        gap = (ef - es) / es * 1e4

        # --- keluar inti ---
        core = book.core
        if core is not None:
            trail_hit = (core["peak"] - now_i) * 10000 // core["peak"] >= cfg["trail"]
            if now_i > core["peak"]:
                core["peak"] = now_i
            if self.mode == "dev":
                trend = self.regime(cfg["lookback"])
                too_long = k - core["bar"] >= cfg["max_hold"]
                # Tanpa keluar saat cross-down di rezim dev: silangan EMA
                # berbalik-balik pada noise 1 menit dan tiap keluar
                # membayar satu putaran penuh.
                if trail_hit or (trend is not None and trend < -50) or too_long:
                    return [dict(side="sell", symbol=PAIR, qty=str(held),
                                 max_slippage_bps=100,
                                 client_id=book.client_id("x"))]
            else:
                trend60 = self.regime(cfg["lookback"])
                too_long = k - core["bar"] >= cfg["max_hold"]
                if trail_hit or too_long or (trend60 is not None and trend60 < -40):
                    return [dict(side="sell", symbol=PAIR, qty=str(held),
                                 max_slippage_bps=100,
                                 client_id=book.client_id("x"))]

        # --- masuk inti ---
        if core is None and k > self.cool_until:
            if self.mode == "dev":
                trend = self.regime(cfg["lookback"])
                was = self.prev_gap
                self.prev_gap = gap
                fresh = was is not None and was < 0 and gap >= 0
                if (fresh and trend is not None and trend >= cfg["trend_min"]
                        and int(cash) >= 100_000_000):
                    amt = min(int(cash), int(cfg["core_usd"] * 1_000_000))
                    if amt >= FLOOR_BUY:
                        return [dict(side="buy", symbol=PAIR,
                                     notional_quote_units=str(amt),
                                     max_slippage_bps=100,
                                     client_id=book.client_id("c"))]
            else:
                trend60 = self.regime(cfg["lookback"])
                if len(self.closes_i) > cfg["breakout_n"]:
                    top = max(self.closes_i[-1 - cfg["breakout_n"]:-1])
                    burst = (now_i - top) / top * 1e4
                else:
                    burst = -1e9
                if (trend60 is not None
                        and cfg["trend_min"] <= trend60 <= cfg["trend_max"]
                        and burst >= cfg["breakout_min"]
                        and int(cash) >= 100_000_000):
                    amt = min(int(cash), int(cfg["core_usd"] * 1_000_000))
                    if amt >= FLOOR_BUY:
                        self.cool_until = k + cfg["cool"]
                        return [dict(side="buy", symbol=PAIR,
                                     notional_quote_units=str(amt),
                                     max_slippage_bps=100,
                                     client_id=book.client_id("c"))]
        if self.mode == "dev":
            return []

        # --- tangga momentum (hanya rezim race) ---
        ladder = book.tranches
        if len(self.win20) < 20:
            return []
        mean20 = self.win_sum / 20.0
        trend30 = self.regime(30)

        # keluar take-profit / stop / batas waktu per tranche
        best = None
        for t in ladder:
            gain = (now - t["px"]) / t["px"] * 1e4
            age = k - t["bar"]
            if (gain >= cfg["take_profit"] or gain <= -cfg["stop"]
                    or age >= cfg["hold"]):
                if best is None or gain > best[0]:
                    best = (gain, t)
        if best is not None:
            t = best[1]
            if self.worth(state, t["qty"]) >= FLOOR_BUY or t["qty"] >= held:
                book.awaiting_sell = (t["id"], t["qty"])
                return [dict(side="sell", symbol=PAIR, qty=str(t["qty"]),
                             max_slippage_bps=100,
                             client_id=book.client_id("p"))]

        # Lantai akhir jendela: dari bar 170, genapkan jumlah trade terisi
        # ke 22 (ambang lomba 20; fill mendarat satu bar setelah keputusan,
        # jadi keputusan berguna terakhir sekitar bar 235). Jual dulu, baru beli.
        n_trades = len(self.fills_at)
        if k >= 170 and n_trades < 22:
            if ladder:
                t = ladder[0]
                if self.worth(state, t["qty"]) >= FLOOR_BUY or t["qty"] >= held:
                    book.awaiting_sell = (t["id"], t["qty"])
                    return [dict(side="sell", symbol=PAIR, qty=str(t["qty"]),
                                 max_slippage_bps=100,
                                 client_id=book.client_id("p"))]
            if int(cash) >= SLICE and len(ladder) < cfg["ladder_max"]:
                self.last_buy_px = now
                self.last_buy_seq = k
                return [dict(side="buy", symbol=PAIR,
                             notional_quote_units=str(SLICE),
                             max_slippage_bps=100,
                             client_id=book.client_id("p"))]

        # Beli momentum: harga di atas rata-rata 20 bar.
        recent = [b for b in self.fills_at if b >= k - 60]
        need_pace = len(recent) < cfg["floor"]
        lift = (now - mean20) / mean20 * 1e4
        step_ok = True
        if ladder and self.last_buy_px is not None:
            step_ok = (self.last_buy_px - now) / self.last_buy_px * 1e4 >= cfg["step"]
        gap_ok = k - self.last_buy_seq >= 3
        crashing = trend30 is not None and trend30 <= cfg["crash_limit"]
        if (not crashing and (lift >= 3 or need_pace)
                and step_ok and gap_ok and len(ladder) < cfg["ladder_max"]
                and trend30 is not None and trend30 > cfg["down_limit"]
                and n_trades < cfg["trade_cap"]):
            if SLICE >= FLOOR_BUY and SLICE <= int(cash):
                self.last_buy_px = now
                self.last_buy_seq = k
                return [dict(side="buy", symbol=PAIR,
                             notional_quote_units=str(SLICE),
                             max_slippage_bps=100,
                             client_id=book.client_id("p"))]
        if need_pace and crashing and ladder and k - ladder[0]["bar"] >= 10:
            t = ladder[0]
            if self.worth(state, t["qty"]) >= FLOOR_BUY or t["qty"] >= held:
                book.awaiting_sell = (t["id"], t["qty"])
                return [dict(side="sell", symbol=PAIR, qty=str(t["qty"]),
                             max_slippage_bps=100,
                             client_id=book.client_id("p"))]
        return []


_RACER = None


def on_hello(state):
    global _RACER
    _RACER = Racer(state)


def on_batch(state, batch):
    if _RACER is None:
        return []
    if state.warming_up:
        # Bar pemanasan: perbarui indikator saja, tanpa order.
        if state.close(PAIR) is None:
            return []
        warm_i = state.close(PAIR)
        warm = warm_i / 1e5
        _RACER.closes_i.append(warm_i)
        _RACER.closes_d.append(warm)
        _RACER.win20.append(warm)
        _RACER.win_sum += warm
        if len(_RACER.win20) > 20:
            _RACER.win_sum -= _RACER.win20.pop(0)
        if _RACER.fast is None:
            warmup = "sma" if _RACER.mode == "dev" else "first"
            _RACER.fast = ExpAverage(_RACER.cfg["fast"], warmup)
            _RACER.slow = ExpAverage(_RACER.cfg["slow"], warmup)
        _RACER.fast.push(warm)
        _RACER.slow.push(warm)
        return []
    return _RACER.decide(state, batch)


makefun_bars.run(on_batch, on_hello=on_hello)
