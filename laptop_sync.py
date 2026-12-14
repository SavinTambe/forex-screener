#!/usr/bin/env python3
"""
Phone sync helper (laptop side) - sends your laptop's MT5 scans to the phone app.

What it does, in a loop:
  * Mon-Fri 08:15-22:45 IST: runs the normal screener (MT5, read-only) every 10 minutes and uploads the
    result to your GitHub repo, so the phone app shows exactly what the laptop shows.
  * Any time: when you press "Scan now" in the phone app, it notices within ~20 seconds, runs a fresh
    MT5 scan and uploads it.
  * Every minute (when MT5 is open): updates your trade journal, output/journal/my_trades.html. The journal
    stays on the laptop - it is never uploaded. Uploaded scans hide your balance and today's P&L (--public).

It never places orders and never touches your normal files: it writes to output/phone_sync/ only
(not output/forex_dashboard.html, not output/history/), and it does not send emails.

Needs github_token.txt in this folder: a GitHub fine-grained token for ONLY the forex-screener repo with
  Contents: Read and write   +   Actions: Read-only
Usage:
  python laptop_sync.py --stop    stop the background copy
  python laptop_sync.py           run the loop (normally started hidden by "Setup Phone Sync.bat")
  python laptop_sync.py --test    check the token, do one scan + upload, then exit
"""
import argparse
import base64
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

REPO = "SavinTambe/forex-screener"
BRANCH = "main"
SCAN_DAYS = {0, 1, 2, 3, 4}            # Mon-Fri
SCAN_FROM, SCAN_TO = "08:15", "22:45"  # IST
SCAN_EVERY_MIN = 10
POLL_SEC = 20                           # how often to check for "Scan now" from the phone
SCAN_TIMEOUT_SEC = 300

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, "github_token.txt")
OUT = os.path.join(HERE, "output", "phone_sync")
LOG = os.path.join(OUT, "sync_log.txt")
STATE = os.path.join(OUT, "sync_state.json")
PIDFILE = os.path.join(OUT, "sync.pid")
IST = timezone(timedelta(hours=5, minutes=30))
LOCK_PORT = 47613
JOURNAL = True                          # keep output/journal/ (your MT5 trades) up to date - laptop only


def log(msg):
    os.makedirs(OUT, exist_ok=True)
    line = f"{datetime.now(IST):%Y-%m-%d %H:%M:%S} IST  {msg}"
    print(line, flush=True)
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 1_000_000:
            os.replace(LOG, LOG + ".old")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def read_token():
    if not os.path.exists(TOKEN_FILE):
        return ""
    for line in open(TOKEN_FILE, encoding="utf-8-sig"):
        line = line.strip()
        if line.startswith(("github_pat_", "ghp_")):
            return line
    return ""


class GH:
    def __init__(self, token):
        self.token = token

    def call(self, method, path, body=None, raw=False):
        url = path if path.startswith("http") else f"https://api.github.com{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "User-Agent": "forex-laptop-sync",
            "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", **({"Content-Type": "application/json"} if data else {})})
        with urllib.request.urlopen(req, timeout=30) as r:
            txt = r.read().decode("utf-8")
            return txt if raw else (json.loads(txt) if txt else {})

    def commit_files(self, files, message):
        """one commit with several text files: {path: text}"""
        for attempt in range(3):
            try:
                head = self.call("GET", f"/repos/{REPO}/git/ref/heads/{BRANCH}")["object"]["sha"]
                base_tree = self.call("GET", f"/repos/{REPO}/git/commits/{head}")["tree"]["sha"]
                tree = self.call("POST", f"/repos/{REPO}/git/trees", {
                    "base_tree": base_tree,
                    "tree": [{"path": p, "mode": "100644", "type": "blob", "content": t} for p, t in files.items()]})
                c = self.call("POST", f"/repos/{REPO}/git/commits",
                              {"message": message, "tree": tree["sha"], "parents": [head]})
                self.call("PATCH", f"/repos/{REPO}/git/refs/heads/{BRANCH}", {"sha": c["sha"], "force": False})
                return c["sha"]
            except urllib.error.HTTPError as ex:
                if ex.code == 422 and attempt < 2:   # someone else pushed in between - retry
                    time.sleep(3)
                    continue
                raise

    def scan_now_requests(self):
        """recent 'Scan now' runs started from the phone"""
        js = self.call("GET", f"/repos/{REPO}/actions/workflows/scan.yml/runs?event=workflow_dispatch&per_page=5")
        return js.get("workflow_runs", [])


def load_state():
    try:
        return json.load(open(STATE, encoding="utf-8"))
    except Exception:
        return {"answered": [], "last_scan_utc": None}


def save_state(st):
    st["answered"] = st["answered"][-50:]
    json.dump(st, open(STATE, "w", encoding="utf-8"))


def mask(text):
    """the phone page is public: hide most of the MT5 account number"""
    return re.sub(r"#(\d+)(\d{3})\b", lambda m: "#" + "*" * len(m.group(1)) + m.group(2), text)


def run_scan():
    """run the normal screener on MT5 into output/phone_sync/. Returns (json_dict or None, error_text)"""
    os.makedirs(OUT, exist_ok=True)
    jpath = os.path.join(OUT, "laptop.json")
    if os.path.exists(jpath):
        os.replace(jpath, jpath + ".prev")
    cmd = [sys.executable, os.path.join(HERE, "forex_screener.py"), "--source", "MT5", "--no-open", "--no-history",
           "--outdir", OUT, "--json", jpath, "--public"]
    flags = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW
    try:
        p = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=SCAN_TIMEOUT_SEC, creationflags=flags,
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    except subprocess.TimeoutExpired:
        return None, "screener took longer than 5 minutes"
    with open(os.path.join(OUT, "last_scan_output.txt"), "w", encoding="utf-8") as f:
        f.write(p.stdout + "\n" + p.stderr)
    if p.returncode != 0 or not os.path.exists(jpath):
        err = [l for l in (p.stdout + p.stderr).splitlines() if "ERROR" in l or "Error" in l]
        return None, (err[-1].strip() if err else f"screener exit code {p.returncode}")[:300]
    return json.load(open(jpath, encoding="utf-8")), ""


def scan_and_upload(gh, reason, run_id=None):
    t0 = time.time()
    js, err = run_scan()
    now = datetime.now(timezone.utc)
    if js is None:
        log(f"scan FAILED ({reason}): {err}")
        if run_id is None:
            return False     # scheduled scan: just skip, the cloud backup takes over after 20 min
        # answer the phone's request so the cloud backup starts at once instead of waiting
        js = {"ok": False, "error": f"Laptop is on but could not read MT5: {err}", "rows": [],
              "generated_utc": now.isoformat(), "source": "laptop"}
        files = {}
    else:
        js["ok"] = True
        files = {}
        dash = os.path.join(OUT, "forex_dashboard.html")
        if os.path.exists(dash):
            files["data/dashboard.html"] = mask(open(dash, encoding="utf-8").read())
    js["laptop_reason"] = reason
    js["answered_run_id"] = run_id
    js["uploaded_utc"] = now.isoformat()
    files["data/laptop.json"] = mask(json.dumps(js, ensure_ascii=False, indent=1))
    try:
        sha = gh.commit_files(files, f"laptop scan {datetime.now(IST):%d %b %H:%M} IST ({reason})")
        log(f"uploaded {reason}: {len(js.get('rows', []))} rows, {time.time() - t0:.0f}s, commit {sha[:7]}")
        return True
    except Exception as ex:
        log(f"upload FAILED ({reason}): {ex}")
        return False


def in_scan_window(now_ist):
    if now_ist.weekday() not in SCAN_DAYS:
        return False
    hm = now_ist.strftime("%H:%M")
    return SCAN_FROM <= hm <= SCAN_TO


def check_token(gh):
    info = gh.call("GET", f"/repos/{REPO}")
    if not info.get("permissions", {}).get("push"):
        raise RuntimeError("token can read the repo but cannot write - give it Contents: Read and write")
    gh.scan_now_requests()   # needs Actions: Read
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true", help="check token, one scan + upload, then exit")
    ap.add_argument("--stop", action="store_true", help="stop the running phone sync")
    args = ap.parse_args()
    if args.stop:
        try:
            pid = int(open(PIDFILE).read().strip())
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
            else:
                os.kill(pid, 15)
            os.remove(PIDFILE)
            log(f"phone sync stopped (pid {pid})")
        except Exception as ex:
            print("phone sync does not seem to be running:", ex)
        return
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    tok = read_token()
    if not tok:
        log(f"No token in {TOKEN_FILE} - run 'Setup Phone Sync.bat'.")
        sys.exit(2)
    gh = GH(tok)
    try:
        check_token(gh)
    except Exception as ex:
        log(f"GitHub token problem: {ex}")
        sys.exit(3)
    if args.test:
        log("token OK - running one test scan...")
        ok = scan_and_upload(gh, "setup test")
        sys.exit(0 if ok else 4)

    # only one copy may run
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        lock.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        log("phone sync is already running - this copy exits.")
        sys.exit(0)

    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    st = load_state()
    started = datetime.now(timezone.utc)
    log(f"phone sync started (scans {SCAN_FROM}-{SCAN_TO} IST Mon-Fri every {SCAN_EVERY_MIN} min + Scan now)")
    last_poll_err = 0
    journal, last_journal, last_journal_err = None, 0.0, 0.0
    while True:
        try:
            now = datetime.now(timezone.utc)
            # 1) "Scan now" from the phone
            try:
                for run in sorted(gh.scan_now_requests(), key=lambda r: r["created_at"]):
                    created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
                    if run["id"] in st["answered"] or now - created > timedelta(minutes=10) \
                            or created < started - timedelta(minutes=10):
                        continue
                    st["answered"].append(run["id"])
                    save_state(st)
                    log(f"Scan now request {run['id']} from the phone")
                    if scan_and_upload(gh, "Scan now", run["id"]):
                        st["last_scan_utc"] = datetime.now(timezone.utc).isoformat()
                        save_state(st)
            except Exception as ex:
                if time.time() - last_poll_err > 1800:
                    log(f"could not check for Scan now requests: {ex}")
                    last_poll_err = time.time()
            # 2) trade journal (laptop only, never uploaded): check MT5 for new / closed trades every minute
            if JOURNAL and time.time() - last_journal >= 60:
                last_journal = time.time()
                try:
                    if journal is None:
                        import journal as journal_mod
                        journal = journal_mod.Journal()
                    for ev in journal.update():
                        log("journal: " + ev)
                except Exception as ex:
                    if time.time() - last_journal_err > 1800:
                        log(f"journal: could not read MT5 trades: {ex}")
                        last_journal_err = time.time()
            # 3) scheduled scan every 10 min (at :x5, 20 s after the 5-min candle closes)
            now_ist = datetime.now(IST)
            last = st.get("last_scan_utc")
            age = (now - datetime.fromisoformat(last)).total_seconds() / 60 if last else 1e9
            if in_scan_window(now_ist) and age >= SCAN_EVERY_MIN - 1 and now_ist.minute % 10 == 5 \
                    or in_scan_window(now_ist) and age >= SCAN_EVERY_MIN + 6:
                st["last_scan_utc"] = now.isoformat()
                save_state(st)
                scan_and_upload(gh, "every 10 min")
        except Exception as ex:
            log(f"loop error: {ex}")
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
