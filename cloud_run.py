#!/usr/bin/env python3
"""GitHub Actions entry point: run one cloud scan and build the site/ folder for GitHub Pages.
If the scan fails, the previous good scan is kept and the error is shown on top of it."""
import json, os, shutil, subprocess, sys, urllib.request
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "site")
os.makedirs(SITE, exist_ok=True)
owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
repo = os.environ.get("GITHUB_REPOSITORY", "/").split("/")[-1]
prev = {}
if owner and repo:
    try:
        url = f"https://{owner.lower()}.github.io/{repo}/latest.json"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "forex-screener"}), timeout=20) as r:
            prev = json.loads(r.read().decode("utf-8"))
    except Exception as ex:
        print("no previous scan:", ex)

out_json = os.path.join(SITE, "latest.json")
code = subprocess.call([sys.executable, os.path.join(HERE, "forex_screener.py"), "--source", "TWELVEDATA",
                        "--no-open", "--json", out_json])
ist = timezone(timedelta(hours=5, minutes=30))
if code != 0:
    err = ""
    try:
        err = json.load(open(out_json, encoding="utf-8")).get("error") or ""
    except Exception:
        pass
    msg = f"Latest scan FAILED at {datetime.now(ist):%a %d %b %H:%M} IST: {err or 'see GitHub Actions log'}"
    if prev.get("rows"):
        prev["error"] = msg + " - showing the last good scan below."
        json.dump(prev, open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    else:
        json.dump({"error": msg, "rows": [], "generated_ist": "", "generated_utc": ""}, open(out_json, "w", encoding="utf-8"))
dash = os.path.join(HERE, "output", "forex_dashboard.html")
if code == 0 and os.path.exists(dash):
    shutil.copy(dash, os.path.join(SITE, "dashboard.html"))
elif owner:
    try:  # keep the previous dashboard
        url = f"https://{owner.lower()}.github.io/{repo}/dashboard.html"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "forex-screener"}), timeout=20) as r:
            open(os.path.join(SITE, "dashboard.html"), "wb").write(r.read())
    except Exception:
        pass
for f in os.listdir(os.path.join(HERE, "app")):
    shutil.copy(os.path.join(HERE, "app", f), os.path.join(SITE, f))
print("site built, scan exit code", code)
