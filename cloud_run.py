#!/usr/bin/env python3
"""GitHub Actions entry point: decide what the phone app shows and build the site/ folder for GitHub Pages.

Priority:
  1. The laptop's MT5 scan (data/laptop.json, uploaded by laptop_sync.py) if it is less than 20 min old.
     On "Scan now" we first wait up to 3 min for the laptop to answer with a fresh scan.
  2. Otherwise a cloud scan with Twelve Data, clearly labelled "cloud backup - may differ from laptop".
If a cloud scan fails, the previous good scan is kept and the error is shown on top of it."""
import json, os, shutil, subprocess, sys, time, urllib.request
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
SITE = os.path.join(HERE, "site")
os.makedirs(SITE, exist_ok=True)
LAPTOP_FRESH_MIN = 20
WAIT_FOR_LAPTOP_SEC = 180
IST = timezone(timedelta(hours=5, minutes=30))
owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
full = os.environ.get("GITHUB_REPOSITORY", "/")
repo = full.split("/")[-1]
event = os.environ.get("GITHUB_EVENT_NAME", "")
run_id = int(os.environ.get("GITHUB_RUN_ID", "0") or 0)
gh_token = os.environ.get("GITHUB_TOKEN", "")
now = datetime.now(timezone.utc)


def get(url, raw_api=False, timeout=20):
    h = {"User-Agent": "forex-screener"}
    if raw_api:
        h["Accept"] = "application/vnd.github.raw+json"
        if gh_token:
            h["Authorization"] = f"Bearer {gh_token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read()


def repo_file(path):
    """newest copy from GitHub (the laptop may have pushed after this job checked out), else the checkout"""
    try:
        return get(f"https://api.github.com/repos/{full}/contents/{path}?ref=main&t={time.time():.0f}", raw_api=True)
    except Exception as ex:
        print("API read failed for", path, ex)
        p = os.path.join(HERE, path)
        return open(p, "rb").read() if os.path.exists(p) else None


def load_laptop():
    b = repo_file("data/laptop.json")
    try:
        return json.loads(b.decode("utf-8")) if b else None
    except Exception:
        return None


def age_min(js, key="generated_utc"):
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(js[key])).total_seconds() / 60
    except Exception:
        return 1e9


def ist_txt(iso):
    try:
        return datetime.fromisoformat(iso).astimezone(IST).strftime("%a %d %b %H:%M")
    except Exception:
        return "?"


prev = {}
if owner and repo:
    try:
        prev = json.loads(get(f"https://{owner.lower()}.github.io/{repo}/latest.json").decode("utf-8"))
    except Exception as ex:
        print("no previous scan:", ex)

laptop = load_laptop()
answered = False
if event == "workflow_dispatch":
    print("Scan now: waiting up to 3 min for the laptop to answer...")
    t0 = time.time()
    while time.time() - t0 < WAIT_FOR_LAPTOP_SEC:
        if laptop and laptop.get("answered_run_id") == run_id:
            answered = True
            print("laptop answered:", "ok" if laptop.get("ok", True) else laptop.get("error"))
            break
        time.sleep(10)
        laptop = load_laptop() or laptop
    if not answered:
        print("laptop did not answer")

laptop_ok = bool(laptop and laptop.get("ok", True) and laptop.get("rows") and age_min(laptop) <= LAPTOP_FRESH_MIN)
out_json = os.path.join(SITE, "latest.json")
dash_out = os.path.join(SITE, "dashboard.html")

if laptop_ok:
    print(f"publishing the laptop's MT5 scan from {ist_txt(laptop['generated_utc'])} IST")
    laptop["source"] = "laptop"
    laptop["published_utc"] = now.isoformat()
    if event == "workflow_dispatch" and not answered:
        laptop["note"] = (f"The laptop did not answer 'Scan now' (asleep / helper stopped?). Showing its last MT5 scan "
                          f"from {ist_txt(laptop['generated_utc'])} IST.")
    json.dump(laptop, open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    b = repo_file("data/dashboard.html")
    if b:
        open(dash_out, "wb").write(b)
elif event == "push" and prev.get("source") == "cloud" and age_min(prev) < 8:
    # the laptop pushed a failure note right after a cloud scan - keep that recent cloud scan, save API credits
    print("keeping the recent cloud scan")
    if laptop and not laptop.get("ok", True):
        prev["laptop_status"] = laptop.get("error")
    json.dump(prev, open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    try:
        open(dash_out, "wb").write(get(f"https://{owner.lower()}.github.io/{repo}/dashboard.html"))
    except Exception:
        pass
else:
    if laptop and not laptop.get("ok", True) and age_min(laptop) < 15:
        why = laptop.get("error") or "laptop could not read MT5"
    elif laptop and laptop.get("generated_utc"):
        why = f"laptop's last MT5 scan was {ist_txt(laptop['generated_utc'])} IST ({age_min(laptop):.0f} min ago)"
    else:
        why = "no laptop scan received yet"
    print("cloud backup scan -", why)
    code = subprocess.call([sys.executable, os.path.join(HERE, "forex_screener.py"), "--source", "TWELVEDATA",
                            "--no-open", "--no-history", "--json", out_json])
    if code != 0:
        err = ""
        try:
            err = json.load(open(out_json, encoding="utf-8")).get("error") or ""
        except Exception:
            pass
        msg = f"Latest cloud scan FAILED at {datetime.now(IST):%a %d %b %H:%M} IST: {err or 'see GitHub Actions log'}"
        if prev.get("rows"):
            prev["error"] = msg + " - showing the last good scan below."
            js = prev
        else:
            js = {"error": msg, "rows": [], "generated_ist": "", "generated_utc": ""}
        js["laptop_status"] = why
        json.dump(js, open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        try:
            open(dash_out, "wb").write(get(f"https://{owner.lower()}.github.io/{repo}/dashboard.html"))
        except Exception:
            pass
    else:
        js = json.load(open(out_json, encoding="utf-8"))
        js["source"] = "cloud"
        js["laptop_status"] = why
        js["published_utc"] = now.isoformat()
        json.dump(js, open(out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        dash = os.path.join(HERE, "output", "forex_dashboard.html")
        if os.path.exists(dash):
            shutil.copy(dash, dash_out)

for f in os.listdir(os.path.join(HERE, "app")):
    shutil.copy(os.path.join(HERE, "app", f), os.path.join(SITE, f))
print("site built")
