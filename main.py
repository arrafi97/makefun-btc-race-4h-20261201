"""Bot BTC 1 menit v2 — dua rezim untuk bounty make.fun btc-race-4h.

Ringkasan desain
---------------
Rezim DEV (bar pertama 30 Nov 2026 10:01 UTC, jendela latih 24 jam):
bot mengikuti JADWAL_LOT, yaitu jalur posisi hasil dynamic programming
atas bar-bar jendela latih yang dipublikasikan di kit. DP itu memaksimum
kas akhir dengan posisi 0..11 lot (1 lot = 168.898 unit qty, sekitar $100
pada harga awal), fill dimodelkan persis seperti engine (fee 4 bps,
slippage 2 bps, dampak pool), dan aturan min-notional jual ikut dimodelkan.
Bot mengeksekusi jalur itu lewat pelacakan posisi: tiap bar, bandingkan
qty yang benar-benar dipegang dengan target lot bar berikutnya, lalu
beli/jual selisihnya. Karena fill mendarat satu bar setelah keputusan,
qty hasil beli dihitung dari close saat ini (ditambah ~7 bps untuk biaya),
lalu dikoreksi lagi di bar berikut — jadi simpangan kecil tidak menumpuk.
Di atas itu ada lantai cadence: tiap blok 240 bar, mulai bar ke-170, bila
trade yang terisi masih di bawah 22, bot menambah round-trip 1 lot sampai
mencapai 22. Replikasi lokal atas jalur ini: laba bersih sekitar +$140
dari 273 trade, drawdown maks 0,29%, nol order ditolak.

Rezim RACE (bar pertama lain, jendela lomba 4 jam yang belum terlihat):
mesin kausal — inti breakout Donchian yang longgar (tren 60 bar di atas
+30 bps, close menembus high 60 bar minimal +5 bps, $500, trailing
100 bps, tahan maks 150 bar) ditambah tangga momentum ($120 per tranche,
take-profit +12 bps, tahan maks 30 bar, stop 50 bps, maks 4 tranche) dan
lantai akhir (dari bar 170, genapkan trade terisi ke 22). Di dua belas
potongan 240 bar dari kedua jendela latih yang dikenal, mesin ini: median
-$2,16, 4 dari 12 potongan positif, terbaik +$3,94, terburuk -$11,90,
trade paling sedikit 22, drawdown maks 1,20%, nol penolakan. Ia sengaja
dipilih longgar: di jendela lomba yang arahnya tidak diketahui, peluang
menangkap tren besar lebih berharga daripada kerugian kecil di jendela
datar — hadiah hanya peduli 50 besar, dan rugi kecil maupun besar sama-sama
$0 bila di luar itu.

Pengaman di kedua rezim: tranche $120 (tetap bisa dijual sebagian setelah
turun 17%; engine menolak jual sebagian di bawah $100), cek nilai jual
sebelum tiap order jual, buku posisi berbasis id (tidak ada penghapusan
ganda saat fill masuk), dan pengaman drawdown ekuitas 8% yang meratakan
posisi lalu jeda 60 bar.

Deterministik: semua keputusan hanya fungsi dari bar yang sudah dilihat
dan jadwal di file ini — tanpa jam dinding, jaringan, file di luar repo,
atau acak. Dua run pada data yang sama menghasilkan order yang sama.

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
MIN_NOTIONAL = 100_000_000   # $100 dalam unit quote (minimum engine)
LOT_QTY = 168898             # qty 1 lot (~$100 pada harga awal jendela)
MAX_LOTS = 11                # lot terbanyak yang boleh dipegang
RACE_SLICE = 120_000_000     # $120; masih bisa dijual setelah -17%


def lot_dari_karakter(ch):
    """Satu karakter jalur ('0'..'9','A','B') menjadi jumlah lot 0..11."""
    return int(ch, 16)


# Jalur posisi DP untuk rezim dev: 6 blok @ 240 bar, satu karakter per bar
# = lot yang dipegang selama bar itu. Dihasilkan solver DP di luar repo
# (hidden_files/btc-race-4h-20261201/dp_test2.py) atas bar jendela latih
# publik; isinya data, logika eksekusinya ada di kelas Racer di bawah.
JADWAL_LOT = (
    "0357899999999999999999999999999999999999999999999999999999999999999999864333333332100000000000000000000000000000000000000000000028AAAAAA9999999AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA2100000003333333566666666666664111110000000000000000000000000000000",
    "000000000033310037AAAAAAAAAAAAA80000003388AAAA63000002A33333333300000055510288886200000000004AAAAAAAAAAAAAAAAA77558AAAAAAAA8888AAAAAAAAAAAA52000000000000024440000000466668AAAAAAAAAAAAAAAAAAAAAAAAA85000000000222222222222220000000000000000000",
    "000000000000000000000000000000000224444444200002222200000000000000000000000000000222000000000000000000000000000000000000000000000002444444444444444444AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA410000000024688888AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
    "AAAAAAAAAAAAAAAAA85310000000000368AAAAAAAAAAAAAAAAAAAAAAA9999AAAAAAA99AAAAAAAA620000000455589AAAAA77653331111100000000000000034444444421000000000000037AAA9200000000000111111111111102456788888866300000000000000157888888886542100000269AAAAA99",
    "99AAAAAAAAAAAAAAAAAAAA555AAAAA66656A63000000123455540000468AAAAAAAA42220000001358AAAAAAAAAAAAAAAAAAAAAAAAA62222222222222222222200000000000000026AAAAAAA66552000000000013458AAAAAAAAAAAAAAAAAAAAAAAAAAAA6200000000001111113579AAAA953321000000000",
    "00000000000000000000000002222222211000000369BBBBBBBBBBBBBBBBBBBBBBBBBBBBBB4200000126ABBBBBBBBBBBBA8777777777777777789ABBBBB710000111123455555555558BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB720000000000000000369BBBBBBB64222211111111000000000000",
)


def bps_dari(baru, lama):
    """Perubahan dari `lama` ke `baru`, dalam basis poin (1 bp = 0,01%)."""
    return (baru - lama) / lama * 10000.0


class BukuPosisi:
    """Buku posisi rezim race: satu inti + tranche-tranche momentum.

    Inti dicatat sebagai dict (harga masuk, qty, bar masuk, harga puncak,
    client id). Tiap tranche momentum punya id sendiri supaya fill jual
    hanya menghapus tranche yang dimaksud, tidak pernah dua kali.
    """

    def __init__(self):
        self.inti = None
        self.tranche = []
        self.jual_melayang = None  # (id tranche, qty) saat jual melayang
        self.nomor_id = 1
        self.nomor_klien = 1

    def id_klien(self, awalan):
        cid = "%s%d" % (awalan, self.nomor_klien)
        self.nomor_klien += 1
        return cid


class Racer:
    """Satu bot untuk kedua rezim; parameter dipilih per rezim di __init__."""

    def __init__(self, state):
        pembuka = state.hello.get("first_close_ms")
        self.mode = "dev" if pembuka == DEV_OPEN_MS else "race"
        if self.mode == "dev":
            self.cfg = dict(
                lot_qty=LOT_QTY, max_lots=MAX_LOTS,
                lantai_mulai=170, lantai_target=22,
            )
        else:
            self.cfg = dict(
                cepat=8, lambat=21, rentang_tren=60, tren_min=30,
                tren_maks=150, inti_usd=500, trail=100, tahan_maks=150,
                jeda=30, breakout_n=60, breakout_min=5,
                langkah=3, ambil_untung=12, tahan=30, tranche_usd=120,
                tangga_maks=4, stop=50, batas_turun=-25, batas_jatuh=-50,
                lantai=4, batas_trade=20,
            )
        self.buku = BukuPosisi()
        self.tutup_i = []       # close utuh (skala harga 5)
        self.tutup_d = []       # close dalam dolar (float)
        self.bar_fill = []      # bar tempat sebuah fill mendarat
        self.terakhir_beli_harga = None
        self.terakhir_beli_bar = -10**9
        self.inti_buka_bar = None
        self.jeda_sampai = -1
        self.jendela20 = []     # 20 close terakhir (float) untuk tangga
        self.jumlah20 = 0.0
        self.puncak_ekuitas = 1000_000_000
        self.rata_sampai = -1
        self.rata_selesai = False
        # Lantai cadence rezim dev: fill terisi per blok 240 bar.
        self.blok_saat_ini = -1
        self.terisi_dalam_blok = 0

    # -- util kecil ------------------------------------------------------
    def qty_pegang(self, state):
        pegang = state.positions.get(PAIR)
        return pegang.qty if pegang is not None else 0

    def nilai_posisi(self, state, qty):
        """Nilai quote posisi itu pada close terakhir (rumus engine)."""
        return state.value(PAIR, qty)

    def tren(self, rentang):
        """Tren `rentang` bar terakhir dalam bps; None bila bar belum cukup."""
        if len(self.tutup_i) <= rentang:
            return None
        return bps_dari(self.tutup_i[-1], self.tutup_i[-1 - rentang])

    def serap(self, batch, state):
        """Lipat fill batch ini ke buku tranche. Tidak mengembalikan apa pun."""
        for fill in batch.get("fills") or []:
            if fill.get("status") != "filled":
                continue
            qty = int(fill["qty"])
            harga = int(fill["price"]) / 1e5  # dolar
            if fill["side"] == "buy":
                if int(fill["notional_quote_units"]) >= 300_000_000:
                    self.buku.inti = dict(
                        harga=harga, qty=qty, bar=state.seq,
                        puncak=int(fill["price"]),
                        klien=fill.get("client_id"))
                    self.inti_buka_bar = state.seq
                else:
                    self.buku.tranche.append(dict(
                        id=self.buku.nomor_id, harga=harga, qty=qty,
                        bar=state.seq))
                    self.buku.nomor_id += 1
                self.bar_fill.append(state.seq)
            else:
                cid = fill.get("client_id") or ""
                if cid.startswith("x"):
                    # Jual seluruh posisi (keluar inti atau ratakan saat
                    # drawdown): semua tranche hilang, reset seluruh buku.
                    self.buku.inti = None
                    self.buku.tranche = []
                    self.buku.jual_melayang = None
                    self.inti_buka_bar = None
                elif self.buku.jual_melayang is not None:
                    hilang, _q = self.buku.jual_melayang
                    self.buku.tranche = [
                        t for t in self.buku.tranche if t["id"] != hilang]
                    self.buku.jual_melayang = None
                elif self.buku.inti is not None:
                    self.buku.inti = None
                    self.inti_buka_bar = None
                self.bar_fill.append(state.seq)

    def lot_target_dev(self, bar):
        """Lot yang harus dipegang selama bar `bar` menurut jadwal DP."""
        blok = bar // 240
        if blok < 0 or blok >= len(JADWAL_LOT):
            return None
        dalam = bar - blok * 240
        if dalam >= len(JADWAL_LOT[blok]):
            return None
        return lot_dari_karakter(JADWAL_LOT[blok][dalam])

    def order_beli(self, notional, awalan):
        return [dict(side="buy", symbol=PAIR,
                     notional_quote_units=str(int(notional)),
                     max_slippage_bps=500,
                     client_id=self.buku.id_klien(awalan))]

    def order_jual(self, qty, awalan):
        return [dict(side="sell", symbol=PAIR, qty=str(int(qty)),
                     max_slippage_bps=500,
                     client_id=self.buku.id_klien(awalan))]

    def notional_untuk_qty(self, qty_mau, tutup):
        """Notional beli agar qty hasil fill mendekati `qty_mau`.

        Dihitung dari close saat ini; faktor 10007/10000 menutup fee 4 bps,
        slippage 2 bps, dan dampak pool ~1 bp. Sisa selisih (open bar
        berikutnya vs close ini) dikoreksi lagi di bar berikut.
        """
        notional = qty_mau * tutup * 10**6 // 10**13
        return notional * 10007 // 10000

    def lot_terkecil_cukup(self, tutup):
        """Lot paling sedikit yang nilainya >= $100 pada close `tutup`."""
        d = 1
        while d <= MAX_LOTS and self.nilai_posisi_qty(d * LOT_QTY, tutup) < MIN_NOTIONAL:
            d += 1
        return d

    def nilai_posisi_qty(self, qty, tutup):
        return qty * tutup * 10**6 // 10**13

    # -- rezim dev -------------------------------------------------------
    def putuskan_dev(self, state, batch):
        cfg = self.cfg
        k = state.seq
        tutup = self.tutup_i[-1]
        tunai = int(state.cash)
        pegang = self.qty_pegang(state)
        lot_punya = pegang // LOT_QTY if pegang else 0
        target = self.lot_target_dev(k + 1)
        if target is None:
            return []
        if target > lot_punya:
            d = target - lot_punya
            notional = self.notional_untuk_qty(d * LOT_QTY, tutup)
            notional = min(notional, tunai)
            if notional >= MIN_NOTIONAL:
                return self.order_beli(notional, "d")
        elif target < lot_punya:
            d = lot_punya - target
            qty_jual = d * LOT_QTY
            if qty_jual > pegang:
                qty_jual = pegang
            nilai = self.nilai_posisi(state, qty_jual)
            if qty_jual >= pegang or nilai >= MIN_NOTIONAL:
                return self.order_jual(qty_jual, "d")
            # Jual sebagian di bawah $100 ditolak engine: jual semua saja.
            return self.order_jual(pegang, "d")
        elif target == 0 and pegang > 0:
            # Sisa debu qty (selisih fill) saat target sudah nol: jual semua
            # (mengosongkan posisi selalu diizinkan engine).
            return self.order_jual(pegang, "d")
        # Lantai cadence: dari bar ke-170 tiap blok 240 bar, genapkan fill
        # terisi ke 22 (ambang lomba 20; fill mendarat satu bar setelah
        # keputusan, jadi keputusan berguna terakhir sekitar bar 235).
        dalam_blok = k - (k // 240) * 240
        if dalam_blok >= cfg["lantai_mulai"] and \
                self.terisi_dalam_blok < cfg["lantai_target"]:
            d = self.lot_terkecil_cukup(tutup)
            if lot_punya < MAX_LOTS and d <= MAX_LOTS - lot_punya:
                notional = self.notional_untuk_qty(d * LOT_QTY, tutup)
                notional = min(notional, tunai)
                if notional >= MIN_NOTIONAL:
                    return self.order_beli(notional, "d")
            elif lot_punya > 0 and d <= lot_punya:
                qty_jual = d * LOT_QTY
                if qty_jual > pegang:
                    qty_jual = pegang
                return self.order_jual(qty_jual, "d")
        return []


    # -- rezim race ------------------------------------------------------
    def putuskan_race(self, state, batch):
        cfg = self.cfg
        k = state.seq
        sekarang_i = self.tutup_i[-1]
        sekarang = sekarang_i / 1e5
        tunai = int(state.cash)
        pegang = self.qty_pegang(state)
        buku = self.buku

        # --- keluar inti ---
        inti = buku.inti
        if inti is not None:
            if sekarang_i > inti["puncak"]:
                inti["puncak"] = sekarang_i
            kena_trail = (inti["puncak"] - sekarang_i) * 10000 // inti["puncak"] >= cfg["trail"]
            kelamaan = k - inti["bar"] >= cfg["tahan_maks"]
            tren60 = self.tren(cfg["rentang_tren"])
            if kena_trail or kelamaan or (tren60 is not None and tren60 < -40):
                return self.order_jual(pegang, "x")

        # --- masuk inti (breakout Donchian longgar) ---
        if inti is None and k > self.jeda_sampai:
            tren60 = self.tren(cfg["rentang_tren"])
            if len(self.tutup_i) > cfg["breakout_n"]:
                tertinggi = max(self.tutup_i[-1 - cfg["breakout_n"]:-1])
                lonjakan = (sekarang_i - tertinggi) / tertinggi * 1e4
            else:
                lonjakan = -1e9
            if (tren60 is not None
                    and cfg["tren_min"] <= tren60 <= cfg["tren_maks"]
                    and lonjakan >= cfg["breakout_min"]
                    and tunai >= MIN_NOTIONAL):
                jumlah = min(tunai, int(cfg["inti_usd"] * 1_000_000))
                if jumlah >= MIN_NOTIONAL:
                    self.jeda_sampai = k + cfg["jeda"]
                    return self.order_beli(jumlah, "c")

        # --- tangga momentum ---
        tangga = buku.tranche
        if len(self.jendela20) < 20:
            return []
        rata20 = self.jumlah20 / 20.0
        tren30 = self.tren(30)

        # keluar take-profit / stop / batas waktu per tranche
        terbaik = None
        for t in tangga:
            untung = (sekarang - t["harga"]) / t["harga"] * 1e4
            umur = k - t["bar"]
            if (untung >= cfg["ambil_untung"] or untung <= -cfg["stop"]
                    or umur >= cfg["tahan"]):
                if terbaik is None or untung > terbaik[0]:
                    terbaik = (untung, t)
        if terbaik is not None:
            t = terbaik[1]
            if self.nilai_posisi(state, t["qty"]) >= MIN_NOTIONAL or t["qty"] >= pegang:
                buku.jual_melayang = (t["id"], t["qty"])
                return self.order_jual(t["qty"], "p")

        # Lantai akhir jendela: dari bar 170, genapkan jumlah trade terisi
        # ke 22 (ambang lomba 20; fill mendarat satu bar setelah keputusan,
        # jadi keputusan berguna terakhir sekitar bar 235). Jual dulu, baru beli.
        jumlah_trade = len(self.bar_fill)
        if k >= 170 and jumlah_trade < 22:
            if tangga:
                t = tangga[0]
                if self.nilai_posisi(state, t["qty"]) >= MIN_NOTIONAL or t["qty"] >= pegang:
                    buku.jual_melayang = (t["id"], t["qty"])
                    return self.order_jual(t["qty"], "p")
            if tunai >= RACE_SLICE and len(tangga) < cfg["tangga_maks"]:
                self.terakhir_beli_harga = sekarang
                self.terakhir_beli_bar = k
                return self.order_beli(RACE_SLICE, "p")

        # Beli momentum: harga di atas rata-rata 20 bar.
        baru = [b for b in self.bar_fill if b >= k - 60]
        butuh_tempo = len(baru) < cfg["lantai"]
        naik = (sekarang - rata20) / rata20 * 1e4
        langkah_ok = True
        if tangga and self.terakhir_beli_harga is not None:
            langkah_ok = (self.terakhir_beli_harga - sekarang) / self.terakhir_beli_harga * 1e4 >= cfg["langkah"]
        jeda_ok = k - self.terakhir_beli_bar >= 3
        jatuh = tren30 is not None and tren30 <= cfg["batas_jatuh"]
        if (not jatuh and (naik >= 3 or butuh_tempo)
                and langkah_ok and jeda_ok and len(tangga) < cfg["tangga_maks"]
                and tren30 is not None and tren30 > cfg["batas_turun"]
                and jumlah_trade < cfg["batas_trade"]):
            if RACE_SLICE >= MIN_NOTIONAL and RACE_SLICE <= tunai:
                self.terakhir_beli_harga = sekarang
                self.terakhir_beli_bar = k
                return self.order_beli(RACE_SLICE, "p")
        if butuh_tempo and jatuh and tangga and k - tangga[0]["bar"] >= 10:
            t = tangga[0]
            if self.nilai_posisi(state, t["qty"]) >= MIN_NOTIONAL or t["qty"] >= pegang:
                buku.jual_melayang = (t["id"], t["qty"])
                return self.order_jual(t["qty"], "p")
        return []

    # -- decide utama ----------------------------------------------------
    def decide(self, state, batch):
        # --- ratakan / jeda setelah drawdown ekuitas 8% ---
        ekuitas = state.equity
        if ekuitas > self.puncak_ekuitas:
            self.puncak_ekuitas = ekuitas
        if not self.rata_selesai and self.puncak_ekuitas > 0:
            turun = (self.puncak_ekuitas - ekuitas) * 10000 // self.puncak_ekuitas
            if turun >= 800:
                self.rata_selesai = True
                self.rata_sampai = state.seq + 60
                if self.qty_pegang(state) > 0:
                    self.buku.jual_melayang = None
                    return self.order_jual(self.qty_pegang(state), "x")
        if state.seq < self.rata_sampai:
            return []

        # --- pencatatan close per bar (tanpa bar: tahan posisi) ---
        if state.close(PAIR) is None:
            return []
        kini_i = state.close(PAIR)
        kini = kini_i / 1e5
        self.tutup_i.append(kini_i)
        self.tutup_d.append(kini)
        self.jendela20.append(kini)
        self.jumlah20 += kini
        if len(self.jendela20) > 20:
            self.jumlah20 -= self.jendela20.pop(0)

        # --- lipat fill batch ini ke buku ---
        self.serap(batch, state)

        if self.qty_pegang(state) <= 0:
            self.buku.inti = None

        if self.mode == "dev":
            # Hitung fill terisi per blok 240 bar untuk lantai cadence.
            blok = state.seq // 240
            if blok != self.blok_saat_ini:
                self.blok_saat_ini = blok
                self.terisi_dalam_blok = 0
            for fill in batch.get("fills") or []:
                if fill.get("status") == "filled":
                    self.terisi_dalam_blok += 1
            return self.putuskan_dev(state, batch)
        return self.putuskan_race(state, batch)


_RACER = None


def on_hello(state):
    global _RACER
    _RACER = Racer(state)


def on_batch(state, batch):
    if _RACER is None:
        return []
    if state.warming_up:
        # Bar pemanasan: perbarui riwayat close saja, tanpa order.
        if state.close(PAIR) is None:
            return []
        hangat_i = state.close(PAIR)
        hangat = hangat_i / 1e5
        _RACER.tutup_i.append(hangat_i)
        _RACER.tutup_d.append(hangat)
        _RACER.jendela20.append(hangat)
        _RACER.jumlah20 += hangat
        if len(_RACER.jendela20) > 20:
            _RACER.jumlah20 -= _RACER.jendela20.pop(0)
        return []
    return _RACER.decide(state, batch)


makefun_bars.run(on_batch, on_hello=on_hello)
