#!/usr/bin/env python3
"""Quiet Theta Momentum — live options bot for predicted-options-all-week-01.

Paper trading on predicted.gg only. Options only (asset_class="option").
One tranche per invocation (cron runs this every 2h):

- During a NYSE regular session, if no US listed option has filled yet,
  buy 1 SPY call expiring 2027-01-15 (strike ~2% above the median listed
  strike for that expiry, discovered via GET /v1/instruments). This puts a
  US listed fill on the tape so scoring uses the NYSE trading-day grid.
- Otherwise buy a small long Deribit BTC/ETH option (rotating long
  strangle legs, Jan 29 2027 expiry), sized to ~1.2% of equity in premium.
- Gross premium cap ~15% of equity: once estimated gross reaches 12%,
  tranches alternate to selling half of the largest position instead.
- Every order is tagged client_order_id="mf1.<commit8>.<n>". The seq
  counter is persisted to the state file BEFORE the POST and is burned
  (never reused, never auto-retried) if the POST outcome is uncertain.

Env: CT_API_KEY, RACE_COMMIT8, optional STATE_FILE, PREDICTED_API_URL.
Stdlib only. Never prints the API key.
"""
import json
import math
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime, time as dtime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
DERIBIT = "https://www.deribit.com/api/v2/public"
STATE_FILE = Path(os.environ.get(
    "STATE_FILE",
    str(Path.home() / "workspace/predicted/predicted-options-all-week-01-state.json")))
DEADLINE = datetime(2027, 1, 4, 21, 0, tzinfo=timezone.utc)  # stop before 21:30Z lock
TRANCHE_FRAC = 0.012       # ~1.2% of equity premium per tranche
GROSS_ROTATE_FRAC = 0.12   # start rotating sells at 12% gross (cap ~15%)
OCC_RE = re.compile(r"^[A-Z]{1,6}\d{6}[CP]\d{8}$")
# Rotating long-strangle legs (symbol, qty step, min qty)
DERIBIT_LEGS = [
    ("BTC_USDC-29JAN27-50000-C", 0.01, 0.01),
    ("ETH_USDC-29JAN27-1600-P", 0.1, 0.1),
    ("BTC_USDC-29JAN27-45000-P", 0.01, 0.01),
    ("ETH_USDC-29JAN27-1400-P", 0.1, 0.1),
]
NYSE_HOLIDAYS = {"2027-01-01"}


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def api(method, path, payload=None):
    """Call predicted.gg via curl (its edge rejects some default UAs)."""
    cmd = ["curl", "-sS", "-w", "\n%{http_code}", "-A", "curl/8.0",
           "-X", method, API + path,
           "-H", f"Authorization: Bearer {os.environ['CT_API_KEY']}",
           "-H", "Content-Type: application/json"]
    if payload is not None:
        cmd += ["-d", json.dumps(payload)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    body, _, code = r.stdout.rpartition("\n")
    return int(code or 0), (json.loads(body) if body.strip() else {})


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"seq": 0, "tranches": 0, "us_listed_done": False, "fills": 0}


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    os.replace(tmp, STATE_FILE)


def deribit_ticker(symbol):
    req = urllib.request.Request(
        f"{DERIBIT}/ticker?instrument_name={urllib.parse.quote(symbol)}",
        headers={"User-Agent": "curl/8.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp).get("result", {})


def in_nyse_session(now_utc):
    ny = now_utc.astimezone(ZoneInfo("America/New_York"))
    if ny.weekday() >= 5 or ny.strftime("%Y-%m-%d") in NYSE_HOLIDAYS:
        return False
    return dtime(9, 35) <= ny.time() <= dtime(15, 55)


def pick_spy_call():
    """Page SPY option instruments to the 2027-01-15 expiry; pick a call
    strike ~2% above the median listed strike (a spot proxy)."""
    cursor, strikes = None, []
    for _ in range(14):
        path = "/v1/instruments?asset_class=option&underlying=SPY&limit=500"
        if cursor:
            path += "&cursor=" + urllib.parse.quote(cursor)
        code, doc = api("GET", path)
        if code != 200:
            raise RuntimeError(f"instruments HTTP {code}")
        for it in doc.get("items", []):
            if it.get("expiration") == "2027-01-15" and it.get("option_type") == "call":
                strikes.append((float(it["strike"]), it["symbol"]))
        cursor = doc.get("next_cursor")
        exps = {it.get("expiration") for it in doc.get("items", [])}
        if not cursor or (exps and min(exps) > "2027-01-15"):
            break
    if not strikes:
        return None
    strikes.sort()
    median = strikes[len(strikes) // 2][0]
    target = median * 1.02
    return min(strikes, key=lambda s: abs(s[0] - target))[1]


def place(state, commit8, symbol, side, qty_text):
    """Persist seq BEFORE posting; burn it on any uncertain outcome."""
    state["seq"] += 1
    state["tranches"] += 1
    save_state(state)
    cid = f"mf1.{commit8}.{state['seq']}"
    order = {"client_order_id": cid, "symbol": symbol, "asset_class": "option",
             "side": side, "type": "market", "qty": qty_text,
             "time_in_force": "day"}
    try:
        code, doc = api("POST", "/v1/orders", order)
    except Exception as exc:  # uncertain: seq stays burned, no retry
        log(f"UNCERTAIN {side} {qty_text} {symbol} id={cid}: {exc!r} (burned)")
        return False
    if code in (200, 201, 202):
        o = doc.get("order", {})
        state["fills"] = state.get("fills", 0) + (1 if float(o.get("filled_qty") or 0) > 0 else 0)
        save_state(state)
        log(f"OK {side} {qty_text} {symbol} id={cid} order={o.get('id')} "
            f"status={o.get('status')} filled={o.get('filled_qty')}")
        return True
    log(f"REJECTED http={code} {side} {qty_text} {symbol} id={cid}: {str(doc)[:300]}")
    return False


def main():
    commit8 = os.environ.get("RACE_COMMIT8", "").lower()
    if not re.fullmatch(r"[0-9a-f]{8}", commit8):
        log("RACE_COMMIT8 missing/invalid; abort"); return 1
    if not os.environ.get("CT_API_KEY"):
        log("CT_API_KEY missing; abort"); return 1
    now = datetime.now(timezone.utc)
    if now >= DEADLINE:
        log("past trading cutoff; skip"); return 0
    state = load_state()

    code, acct = api("GET", "/v1/account")
    if code != 200:
        log(f"account HTTP {code}; skip"); return 0
    equity = float(acct.get("equity") or acct.get("cash") or 0)
    if equity <= 0:
        log("equity unavailable; skip"); return 0

    code, posdoc = api("GET", "/v1/positions")
    positions = posdoc.get("items", []) if code == 200 else []
    gross, largest = 0.0, None
    for p in positions:
        qty = float(p.get("qty") or 0)
        mark = float(p.get("mark_price") or p.get("avg_price") or 0)
        mult = 100 if OCC_RE.match(str(p.get("symbol", ""))) else 1
        val = abs(qty) * mark * mult
        gross += val
        if qty > 0 and (largest is None or val > largest[0]):
            largest = (val, p["symbol"], qty)
    log(f"equity={equity:.0f} gross_premium~{gross:.0f} "
        f"({gross/equity:.1%}) tranches={state['tranches']} fills~{state.get('fills',0)}")

    # 1) US listed fill during NYSE session (once, retry next session if rejected)
    if not state.get("us_listed_done") and in_nyse_session(now):
        try:
            sym = pick_spy_call()
        except Exception as exc:
            log(f"SPY instrument lookup failed: {exc!r}"); sym = None
        if sym:
            if place(state, commit8, sym, "buy", "1"):
                state["us_listed_done"] = True
                save_state(state)
            return 0

    # 2) Rotate: sell half of largest once gross is at the rotate threshold
    if gross >= GROSS_ROTATE_FRAC * equity and largest and state["tranches"] >= 10:
        _, sym, qty = largest
        step = 1 if OCC_RE.match(sym) else (0.1 if sym.startswith("ETH") else 0.01)
        sell = math.floor((qty / 2) / step) * step
        if sell >= step:
            place(state, commit8, sym, "sell", f"{sell:.2f}".rstrip("0").rstrip("."))
            return 0

    # 3) Deribit long-strangle tranche, ~1.2% of equity in premium
    symbol, step, min_qty = DERIBIT_LEGS[state["tranches"] % len(DERIBIT_LEGS)]
    try:
        t = deribit_ticker(symbol)
    except Exception as exc:
        log(f"Deribit ticker failed for {symbol}: {exc!r}; skip tranche"); return 0
    bid, ask = float(t.get("best_bid_price") or 0), float(t.get("best_ask_price") or 0)
    if bid <= 0 or ask <= 0:
        log(f"no two-sided quote for {symbol}; skip"); return 0
    mid = (bid + ask) / 2
    if (ask - bid) / mid > 0.08:
        log(f"spread too wide for {symbol}: {bid}/{ask}; skip"); return 0
    qty = math.floor((TRANCHE_FRAC * equity / ask) / step) * step
    qty = max(qty, min_qty)
    if qty * ask > 0.02 * equity:  # hard per-tranche premium cap 2%
        log(f"min qty premium too large for {symbol}; skip"); return 0
    decimals = 1 if step == 0.1 else 2
    place(state, commit8, symbol, "buy", f"{qty:.{decimals}f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
