#!/usr/bin/env python3
"""Radar USDT — ambil data per jam, hitung zona & jalur tukar, kirim alert Telegram.

Dijalankan GitHub Actions tiap jam. Menulis:
  data/usdt_history.json  — riwayat per jam (USDT/IDR Indodax, USD/IDR, P2P Wing)
  data/usdt_daily.json    — riwayat harian ~1 tahun (untuk persentil 90 hari & grafik)
  data/latest.json        — ringkasan terbaru untuk halaman
  data/alert_state.json   — status alert supaya Telegram tidak spam

Sumber:
  - Indodax publik (USDT/IDR). Tokocrypto diblokir untuk server luar Indonesia;
    selisih harga keduanya biasanya <0,1% (dicek 1 Des 2026: 18.450 vs 18.440).
  - Yahoo Finance IDR=X (USD/IDR), fallback Frankfurter (ECB, harian).
  - Binance P2P: iklan BELI USDT dibayar USD via WingMoney (= harga kalau kita JUAL USDT).
"""
import json, os, sys, time, statistics, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
UA = {"User-Agent": "Mozilla/5.0 (radar-crypto)"}

REF_AMOUNT = 200          # USDT, contoh hitungan di ringkasan/Telegram
FEE_A = 0.002             # perkiraan fee jual Tokocrypto (0,2%) — bisa diubah di halaman
WITHDRAW_IDR = 10_000     # biaya tarik rupiah Tokocrypto
HOURLY_KEEP_DAYS = 120
WIB = timezone(timedelta(hours=7))


def get(url, data=None, headers=None, tries=3):
    h = dict(UA, **(headers or {}))
    body = json.dumps(data).encode() if data is not None else None
    if body:
        h["Content-Type"] = "application/json"
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers=h)
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode())
        except Exception as e:  # noqa
            last = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"gagal ambil {url}: {last}")


def load(name, default):
    p = os.path.join(DATA, name)
    if os.path.exists(p):
        with open(p) as f:
            return json.load(f)
    return default


def save(name, obj, compact=False):
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, name), "w") as f:
        if compact:
            json.dump(obj, f, separators=(",", ":"))
        else:
            json.dump(obj, f, indent=1, ensure_ascii=False)


# ---------- sumber data ----------

def indodax_ticker():
    t = get("https://indodax.com/api/ticker/usdtidr")["ticker"]
    return {"bid": float(t["buy"]), "ask": float(t["sell"]), "last": float(t["last"]),
            "high24": float(t["high"]), "low24": float(t["low"])}


def indodax_hist(tf, days):
    now = int(time.time())
    rows = get(f"https://indodax.com/tradingview/history_v2?symbol=USDTIDR&tf={tf}&from={now - days * 86400}&to={now}")
    return [(int(r["Time"]), float(r["Close"])) for r in rows]


def yahoo_usdidr(rng, interval):
    for host in ("query1", "query2"):
        try:
            d = get(f"https://{host}.finance.yahoo.com/v8/finance/chart/IDR=X?range={rng}&interval={interval}", tries=2)
            r = d["chart"]["result"][0]
            closes = r["indicators"]["quote"][0]["close"]
            return [(int(t), float(c)) for t, c in zip(r["timestamp"], closes) if c]
        except Exception:
            continue
    return []


def frankfurter_usdidr(days):
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    d = get(f"https://api.frankfurter.dev/v1/{start}..?base=USD&symbols=IDR")
    out = []
    for day, v in sorted(d["rates"].items()):
        ts = int(datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp())
        out.append((ts, float(v["IDR"])))
    return out


def clean_fx(series, win=7, tol=0.006):
    """Yahoo IDR=X sering punya tick palsu (loncat >0,6% lalu balik). Buang titik yang
    menyimpang dari median tetangganya."""
    out = []
    for i, (t, v) in enumerate(series):
        nb = [x for _, x in series[max(0, i - win):i + win + 1]]
        med = statistics.median(nb)
        if abs(v / med - 1) <= tol:
            out.append((t, v))
    return out


def usdidr_now():
    s = clean_fx(yahoo_usdidr("5d", "1h"))
    if s:
        return s[-1][1], "yahoo"
    f = frankfurter_usdidr(7)
    return f[-1][1], "frankfurter"


def p2p_wing():
    d = get("https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search",
            data={"asset": "USDT", "fiat": "USD", "tradeType": "SELL", "page": 1, "rows": 20,
                  "payTypes": ["WingMoney"], "publisherType": None})
    ads = []
    for a in d.get("data") or []:
        ad, adv = a["adv"], a["advertiser"]
        price = float(ad["price"])
        lo = float(ad.get("minSingleTransAmount") or 0)
        rate = float(adv.get("monthFinishRate") or 0)
        # merchant tepercaya & batas minimum masih masuk akal untuk jumlah kecil
        if rate >= 0.97 and lo <= REF_AMOUNT * price * 2.5:
            ads.append(price)
    ads.sort(reverse=True)
    if not ads:
        return None
    top = ads[:3]
    return {"best": top[0], "typical": round(statistics.median(top), 4), "n": len(ads)}


# ---------- perhitungan ----------

def percentile(values, x):
    if not values:
        return None
    below = sum(1 for v in values if v < x)
    equal = sum(1 for v in values if v == x)
    return round(100 * (below + 0.5 * equal) / len(values))


def nearest(series, ts):
    """nilai terakhir di series (sorted) dengan waktu <= ts."""
    val = None
    for t, v in series:
        if t <= ts:
            val = v
        else:
            break
    return val if val is not None else (series[0][1] if series else None)


def build_daily():
    usdt = indodax_hist("1D", 400)
    # Frankfurter (kurs referensi ECB) lebih bersih untuk harian; Yahoo cadangan
    try:
        fx = frankfurter_usdidr(400)
    except Exception:
        fx = clean_fx(yahoo_usdidr("2y", "1d"))
    out = []
    for t, c in usdt:
        u = nearest(fx, t + 86399)
        out.append({"t": t, "usdt": c, "usdidr": round(u, 2) if u else None,
                    "prem": round((c / u - 1) * 100, 3) if u else None})
    return out


def backfill_hourly():
    usdt = indodax_hist("60", 90)
    fx = clean_fx(yahoo_usdidr("1mo", "1h")) or frankfurter_usdidr(40)
    rows = []
    for t, c in usdt:
        u = nearest(fx, t)
        rows.append({"t": t, "bid": c, "ask": None, "usdidr": round(u, 2) if u else None, "p2p": None, "bf": 1})
    return rows


def route_calc(amount, bid, usdidr, p2p, fee=FEE_A):
    a_idr = amount * bid * (1 - fee) - WITHDRAW_IDR
    out = {"amount": amount, "a_idr": round(a_idr)}
    if p2p and usdidr:
        b_usd = amount * p2p
        b_idr = b_usd * usdidr
        out.update({"b_usd": round(b_usd, 2), "b_idr": round(b_idr)})
        out["best"] = "A" if a_idr >= b_idr else "B"
        out["diff_pct"] = round((a_idr / b_idr - 1) * 100, 2)
    return out


def fmt_rp(x):
    return "Rp" + f"{round(x):,}".replace(",", ".")


def telegram(text):
    tok, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("[telegram] token/chat tidak diset, lewati:\n" + text)
        return False
    try:
        get(f"https://api.telegram.org/bot{tok}/sendMessage",
            data={"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}, tries=2)
        return True
    except Exception as e:
        print("[telegram] gagal:", e)
        return False


def main():
    now = datetime.now(timezone.utc)
    hist = load("usdt_history.json", [])
    if not hist:
        print("riwayat kosong → backfill dari Indodax")
        hist = backfill_hourly()

    tk = indodax_ticker()
    usdidr, fx_src = usdidr_now()
    try:
        p2p = p2p_wing()
    except Exception as e:
        print("P2P gagal:", e)
        p2p = None

    ts = int(now.replace(minute=0, second=0, microsecond=0).timestamp())
    hist = [r for r in hist if r["t"] != ts]
    hist.append({"t": ts, "bid": tk["bid"], "ask": tk["ask"], "usdidr": round(usdidr, 2),
                 "p2p": p2p["typical"] if p2p else None})
    cutoff = ts - HOURLY_KEEP_DAYS * 86400
    hist = sorted([r for r in hist if r["t"] >= cutoff], key=lambda r: r["t"])
    save("usdt_history.json", hist, compact=True)

    try:
        daily = build_daily()
        save("usdt_daily.json", daily, compact=True)
    except Exception as e:
        print("daily gagal, pakai yang lama:", e)
        daily = load("usdt_daily.json", [])

    bid = tk["bid"]
    prem = (bid / usdidr - 1) * 100
    h30 = [r["bid"] for r in hist if r["t"] >= ts - 30 * 86400]
    d90 = [r["usdt"] for r in daily if r["t"] >= ts - 90 * 86400]
    p90prem = [r["prem"] for r in daily if r["t"] >= ts - 90 * 86400 and r["prem"] is not None]
    pct30, pct90 = percentile(h30, bid), percentile(d90, bid)
    pprem = percentile(p90prem, prem)

    if pct90 is not None and pct90 >= 80:
        zone, zone_txt = "ATAS", "Harga USDT/IDR tinggi — waktu bagus tukar sebagian ke IDR"
    elif pct90 is not None and pct90 <= 20:
        zone, zone_txt = "BAWAH", "Harga USDT/IDR rendah — tahan, atau simpan sebagai USD (Wing)"
    else:
        zone, zone_txt = "TENGAH", "Harga normal — tidak ada keharusan tukar sekarang"

    route = route_calc(REF_AMOUNT, bid, usdidr, p2p["typical"] if p2p else None)
    min_amt = round(WITHDRAW_IDR / (0.005 * bid))

    latest = {
        "updated": now.isoformat(timespec="seconds"),
        "updated_wib": now.astimezone(WIB).strftime("%d %b %Y %H:%M WIB"),
        "indodax": tk, "usdidr": round(usdidr, 2), "usdidr_src": fx_src,
        "p2p_wing": p2p, "premium_pct": round(prem, 3),
        "pct30": pct30, "pct90": pct90, "premium_pct90": pprem,
        "range30": [min(h30), max(h30)] if h30 else None,
        "range90": [min(d90), max(d90)] if d90 else None,
        "zone": zone, "zone_txt": zone_txt, "route_ref": route,
        "fee_a": FEE_A, "withdraw_idr": WITHDRAW_IDR, "min_amount_fee05": min_amt,
    }
    save("latest.json", latest)

    # ---------- alert ----------
    st = load("alert_state.json", {"zone_atas": False, "last_prem_alert": 0, "last_weekly": ""})
    msgs = []
    rtxt = ""
    if "b_idr" in route:
        win = "Jalur A (jual ke IDR di Tokocrypto)" if route["best"] == "A" else "Jalur B (P2P ke USD Wing)"
        rtxt = (f"\n{REF_AMOUNT} USDT → A: {fmt_rp(route['a_idr'])} bersih · B: ${route['b_usd']} "
                f"(≈{fmt_rp(route['b_idr'])})\nLebih untung: <b>{win}</b> ({abs(route['diff_pct'])}%)")
    head = (f"USDT/IDR {bid:,.0f} · USD/IDR {usdidr:,.0f} · premium {prem:+.2f}%"
            f" · persentil 90h {pct90}").replace(",", ".")

    if pct90 is not None and pct90 >= 85 and not st["zone_atas"]:
        st["zone_atas"] = True
        msgs.append(f"🟢 <b>Radar USDT: zona bagus tukar ke IDR</b>\n{head}{rtxt}\nSaran: tukar sebagian, sisanya tunggu.")
    elif st["zone_atas"] and pct90 is not None and pct90 < 70:
        st["zone_atas"] = False
        msgs.append(f"⚪ <b>Radar USDT: zona atas selesai</b>\n{head}")

    if prem >= 1.5 and ts - st.get("last_prem_alert", 0) >= 6 * 3600:
        st["last_prem_alert"] = ts
        msgs.append(f"⚡ <b>Premium USDT lokal tinggi ({prem:+.2f}%)</b>\nHarga USDT di exchange Indonesia jauh di atas kurs dolar — "
                    f"biasanya cepat turun lagi.\n{head}{rtxt}")

    wib = now.astimezone(WIB)
    wk = wib.strftime("%G-W%V")
    if wib.weekday() == 0 and wib.hour >= 9 and st.get("last_weekly") != wk and not msgs:
        st["last_weekly"] = wk
        msgs.append(f"📅 <b>Radar USDT mingguan</b>\n{head}\nZona: {zone} — {zone_txt}{rtxt}")

    for m in msgs:
        telegram(m)
    save("alert_state.json", st)
    print(json.dumps(latest, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
