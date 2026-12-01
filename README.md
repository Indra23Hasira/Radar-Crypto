# Radar Crypto

Radar pribadi untuk dua aset: **USDT** dan **BTC**.

Halaman: https://indra23hasira.github.io/Radar-Crypto/

## Tab USDT (aktif)

Membantu memutuskan kapan dan lewat jalur mana USDT ditukar:

- **Jalur A**: jual ke IDR di Tokocrypto (fee jual + biaya tarik Rp10.000)
- **Jalur B**: P2P Binance ke USD (WingMoney)

Isi halaman: zona harga USDT/IDR (persentil 30 & 90 hari), premium lokal (USDT/IDR vs USD/IDR),
harga P2P Wing, kalkulator jalur A vs B, dan grafik.

Data diambil tiap jam oleh GitHub Actions (`.github/workflows/usdt-hourly.yml` → `scripts/radar_usdt.py`)
dan disimpan di `data/`. Sumber: Indodax (acuan USDT/IDR, karena API Tokocrypto diblokir untuk server luar
Indonesia; selisih harganya biasanya <0,1%), Yahoo Finance / Frankfurter (USD/IDR), Binance P2P.

### Alert Telegram

Dikirim kalau: masuk zona atas (persentil 90 hari ≥85), keluar zona atas (<70), premium lokal ≥1,5%
(jeda 6 jam), dan ringkasan tiap Senin. Butuh dua secret repo: `TELEGRAM_TOKEN` dan `TELEGRAM_CHAT_ID`.

## Tab BTC

Sementara masih mengarah ke artifact Radar BTC/USDT (update harian 09:00 WIB). Akan dipindah ke repo ini
setelah tab USDT stabil (~1–2 minggu), lalu ditambah analisis likuidasi (short squeeze / long flush)
sebagai masukan sinyal DCA tambahan.
