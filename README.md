# Forex Screener (cloud / phone app)

Opening-range setups for **EURUSD** and **XAUUSD** (gold), shown as a phone app (install from Chrome: ⋮ → Install app).

- Scans run on GitHub Actions every 10 min, Mon–Fri 07:30–22:20 IST, using the **Twelve Data** free feed (secret `TWELVEDATA_API_KEY`).
- The app's **Scan now** button starts a fresh scan (needs a fine-grained token with *Actions: Read and write* for this repository, stored only on the phone).
- Plan setups: Gold early-Asia breakout (1:1), EURUSD Asian range breakout (1:1), Gold New York 30-min ORB (mid stop, 2R, max 2.5 h).
- Cloud prices can differ slightly from an MT5 broker; check levels on your own chart before entering.

Educational tool, not investment advice.
