#!/usr/bin/env python3
"""Proves that two separate devices share ONE database and that concurrent stock changes stay correct.

Run it against your live (Render + PostgreSQL) site, or locally against SQLite:

    python scripts/verify_two_devices.py --url https://your-app.onrender.com \
        --username admin --password '...' --variant-id 12

Use a SCRATCH variant (e.g. create base code ZZTEST with a 1 L pack under any product). The script
changes that variant's stock with audited entries and finally restores the original quantity.
Each "device" is a separate session with its own cookies, exactly like two phones.
Standard library only.
"""
import argparse
import http.cookiejar
import json
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid


class Device:
    def __init__(self, name, base, username, password):
        self.name, self.base = name, base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        page = self._get("/login")
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        body = urllib.parse.urlencode({"csrf_token": token, "username": username, "password": password}).encode()
        self.opener.open(urllib.request.Request(self.base + "/login", data=body), timeout=30).read()
        home = self._get("/")
        m = re.search(r'name="csrf-token" content="([^"]+)"', home)
        if not m:
            sys.exit(f"[{name}] login failed: check username/password")
        self.csrf = m.group(1)

    def _get(self, path):
        return self.opener.open(self.base + path, timeout=30).read().decode()

    def qty(self, variant_id):
        rows = json.loads(self._get("/api/catalog"))["variants"]
        return next(r["qty"] for r in rows if r["id"] == variant_id)

    def post(self, kind, variant_id, quantity, note=None, ref=None):
        body = json.dumps({"kind": kind, "variant_id": variant_id, "quantity": quantity,
                           "note": note or "two-device verification", "reference_id": ref or uuid.uuid4().hex}).encode()
        req = urllib.request.Request(self.base + "/api/stock", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "X-CSRFToken": self.csrf})
        try:
            return json.loads(self.opener.open(req, timeout=60).read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:5000")
    ap.add_argument("--username", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--variant-id", type=int, required=True)
    a = ap.parse_args()
    vid, failures = a.variant_id, []

    def check(label, cond, detail=""):
        print(("PASS  " if cond else "FAIL  ") + label + (f"   {detail}" if detail and not cond else ""))
        if not cond:
            failures.append(label)

    A = Device("phone", a.url, a.username, a.password)
    B = Device("laptop", a.url, a.username, a.password)
    original = A.qty(vid)
    print(f"Starting stock of variant {vid}: {original} cans\n")

    start = 5 if original != 5 else 6
    r = A.post("ADJUST", vid, start, note="verification: set known start")
    check("A sets stock; B sees it immediately", r.get("ok") and B.qty(vid) == start, str(r))
    r = B.post("IN", vid, 3)
    check("B adds 3; A sees it immediately", r.get("ok") and A.qty(vid) == start + 3, str(r))
    r = A.post("OUT", vid, 2)
    check("A removes 2; B sees it immediately", r.get("ok") and B.qty(vid) == start + 1, str(r))
    cur = A.qty(vid)

    ref = uuid.uuid4().hex
    r1, r2 = A.post("IN", vid, 4, ref=ref), B.post("IN", vid, 4, ref=ref)
    check("same confirmation sent from both devices applies once",
          r1.get("ok") and r2.get("ok") and r2.get("duplicate") and A.qty(vid) == cur + 4, f"{r1} {r2}")
    cur = A.qty(vid)

    attempts, results, lock = cur + 8, [], threading.Lock()

    def worker(dev):
        r = dev.post("OUT", vid, 1)
        with lock:
            results.append(bool(r.get("ok")))

    threads = [threading.Thread(target=worker, args=(A if i % 2 else B,)) for i in range(attempts)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    ok = results.count(True)
    check(f"{attempts} simultaneous OUTs from two devices: exactly {cur} succeed (no overselling)",
          ok == cur, f"succeeded={ok}")
    check("final stock is 0, never negative, same on both devices", A.qty(vid) == 0 and B.qty(vid) == 0,
          f"A={A.qty(vid)} B={B.qty(vid)}")

    if original > 0:
        r = B.post("ADJUST", vid, original, note="verification: restore original quantity")
        check(f"original quantity restored ({original})", r.get("ok") and A.qty(vid) == original, str(r))
    else:
        check("original quantity (0) already in place", A.qty(vid) == 0)
    print("\nAll checks passed." if not failures else f"\n{len(failures)} check(s) FAILED.")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
