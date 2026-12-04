# Forex Screener (cloud / phone app)

Opening-range setups for **EURUSD** and **XAUUSD** (gold), shown as a phone app (install from Chrome: ⋮ → Install app).

- Scans run on GitHub Actions every 10 min, Mon–Fri 07:30–22:20 IST, using the **Twelve Data** free feed (secret `TWELVEDATA_API_KEY`).
- The app's **Scan now** button starts a fresh scan (needs a fine-grained token with *Actions: Read and write* for this repository, stored only on the phone).
- Plan setups: Gold early-Asia breakout (1:1), EURUSD Asian range breakout (1:1), Gold New York 30-min ORB (mid stop, 2R, max 2.5 h).
- Cloud prices can differ slightly from an MT5 broker; check levels on your own chart before entering.

Educational tool, not investment advice.

## Laptop MT5 → phone (identical results)

`laptop_sync.py` runs hidden on the laptop (started by **Setup Phone Sync.bat**). Mon–Fri 08:15–22:45 IST it runs the
normal MT5 screener every 10 minutes and uploads `data/laptop.json` + `data/dashboard.html`; it also answers the app's
**Scan now** within ~20 s. The workflow publishes the laptop's scan whenever it is less than 20 minutes old. Only when the
laptop is off/asleep (or doesn't answer Scan now within 3 min) does the cloud scan with Twelve Data, labelled
*Cloud backup – may differ from laptop*.

Laptop token (`github_token.txt`, never committed): fine-grained, this repo only, **Contents: Read and write** +
**Actions: Read-only**.
