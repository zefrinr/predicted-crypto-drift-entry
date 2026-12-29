#!/usr/bin/env python3
"""Padang Crypto Drift: steady crypto perpetuals bot for predicted.gg.

Two modes, chosen by environment:
- Grader mode (PREDICTED_API_KEY unset): copy the PREDICTED.json sitting
  next to this file to /output/PREDICTED.json and exit. That copy is the
  only scored artifact of the sandbox run.
- Live mode (PREDICTED_API_KEY set): run the paper-trading loop against
  https://api.predicted.gg. Paper only; no real money ever moves.

Why it is built this way (the race ranks by MPPM at gamma=10, which
punishes variance hard and pays only above the cash par floor):
- Instruments are BTC/ETH/SOL perpetuals (`<BASE>-PERP.HYPERLIQUID`,
  asset_class "crypto") so the bot can be short in a downtrend instead
  of bleeding as a forced spot long, and no out-of-class fill is possible.
- Exposure is small: at most ~9% of equity per symbol and ~27% gross,
  far below the 5x leverage cap, so liquidation is not a realistic path.
- Direction comes from a three-horizon momentum vote (12h/48h/120h spot
  candles). Two of three horizons must agree past a volatility-scaled
  threshold before any position opens; unanimous votes size up, split
  votes stay in cash. Cash is the default, not the exception.
- Positions are built in ~0.5%-of-equity slices on a 30-minute cycle,
  well under the 25%-of-equity single-order cap, so entry variance is
  averaged away and the fill count clears the race minimum naturally.
- When every vote is flat, a small BTC+ETH baseline long keeps the bot
  participating (crypto drift plus live activity) instead of idling.
- A drawdown guard flattens everything and pauses for 24h if equity
  falls more than 2.5% from its observed peak.
- Resting orders are never cancelled, so the far-below-touch bind order
  in PREDICTED.json can never be disturbed by the live loop.
"""
import http.client
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request

API_ROOT = "https://api.predicted.gg"
BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "Chrome/131 Safari/537.36")

# (symbol, venue quantity increment) for the contracts we trade.
CONTRACTS = [
    ("BTC-PERP.HYPERLIQUID", 0.00001),
    ("ETH-PERP.HYPERLIQUID", 0.0001),
    ("SOL-PERP.HYPERLIQUID", 0.01),
]

# Momentum horizons in hours with their agreement thresholds.
HORIZONS = [(12, 0.006), (48, 0.012), (120, 0.020)]

ENV = os.environ.get
SETTINGS = {
    "commit8": ENV("CRY_COMMIT8", ""),
    "state_path": ENV("CRY_STATE", "crypto-state.json"),
    "deadline": float(ENV("CRY_DEADLINE", "0")),
    "cycle_s": int(ENV("CRY_CYCLE_S", "1800")),
    "max_symbol_frac": float(ENV("CRY_TARGET_FRAC", "0.09")),
    "slice_frac": float(ENV("CRY_SLICE_FRAC", "0.005")),
    "band_frac": float(ENV("CRY_BAND_FRAC", "0.0025")),
    "gross_cap_frac": float(ENV("CRY_MAX_GROSS_FRAC", "0.27")),
    "dd_guard": float(ENV("CRY_DD_GUARD", "0.025")),
    "baseline": {"BTC-PERP.HYPERLIQUID": 0.04, "ETH-PERP.HYPERLIQUID": 0.02},
}


def fetch_json(url, api_key=None, payload=None):
    """GET (or POST when payload given) with backoff on transient errors."""
    headers = {"User-Agent": BROWSER_UA, "Accept-Encoding": "identity"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    body = None
    if payload is not None:
        body = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    problem = None
    for attempt in range(5):
        request = urllib.request.Request(
            url, data=body, headers=headers,
            method="POST" if body else "GET")
        try:
            with urllib.request.urlopen(request, timeout=30) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 502, 503, 504):
                raise
            problem = exc
        except (ConnectionError, TimeoutError, http.client.IncompleteRead,
                urllib.error.URLError) as exc:
            problem = exc
        time.sleep(min(60, 5 * (2 ** attempt)))
    raise problem


def spot_signal(base):
    """Hourly spot candles -> (last price, [momentum per horizon])."""
    url = (f"https://api.exchange.coinbase.com/products/{base}-USD"
           "/candles?granularity=3600")
    rows = fetch_json(url)
    closes = [float(r[4]) for r in sorted(rows, key=lambda r: r[0])]
    if len(closes) < HORIZONS[-1][0] + 1:
        return None
    last = closes[-1]
    momenta = [last / closes[-hours - 1] - 1.0 for hours, _ in HORIZONS]
    return last, momenta


def vote_target(momenta):
    """Signed target fraction from the horizon vote; 0 unless 2+ agree."""
    score = 0
    for momentum, (_, threshold) in zip(momenta, HORIZONS):
        if momentum > threshold:
            score += 1
        elif momentum < -threshold:
            score -= 1
    if abs(score) < 2:
        return 0.0, score
    return SETTINGS["max_symbol_frac"] * score / len(HORIZONS), score


def read_state():
    try:
        with open(SETTINGS["state_path"]) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"counter": 0, "peak_equity": 0.0, "paused_until": 0.0}


def write_state(state):
    tmp = SETTINGS["state_path"] + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, SETTINGS["state_path"])


def held_quantities(api_key):
    data = fetch_json(API_ROOT + "/v1/positions", api_key=api_key)
    rows = []
    if isinstance(data, dict):
        rows = data.get("items") or data.get("positions") or []
    elif isinstance(data, list):
        rows = data
    held = {}
    for row in rows or []:
        qty = 0.0
        for field in ("qty", "quantity", "size", "position_qty", "amount"):
            if row.get(field) is not None:
                qty = float(row[field])
                break
        side = str(row.get("side") or row.get("direction") or "").lower()
        if side in ("short", "sell") and qty > 0:
            qty = -qty
        if qty != 0 and row.get("symbol"):
            held[row["symbol"]] = qty
    return held


def submit_slice(api_key, state, symbol, step, side, qty):
    qty = int(qty / step) * step  # floor to the venue increment
    if qty <= 0:
        raise ValueError(f"qty below increment for {symbol}")
    state["counter"] += 1
    tag = (f"mf1.{SETTINGS['commit8']}.{state['counter']}"
           if SETTINGS["commit8"] else f"crypto-{state['counter']}")
    order = {
        "client_order_id": tag,
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "qty": f"{qty:.8f}".rstrip("0").rstrip(".") or "0",
        "type": "market",
        "time_in_force": "gtc",
    }
    result = fetch_json(API_ROOT + "/v1/orders", api_key=api_key,
                        payload=order)
    write_state(state)
    return result


def run_cycle(api_key, state):
    account = fetch_json(API_ROOT + "/v1/account", api_key=api_key)
    equity = float(account["equity"])
    state["peak_equity"] = max(state.get("peak_equity", 0.0), equity)
    held = held_quantities(api_key)

    views = {}
    for symbol, _step in CONTRACTS:
        base = symbol.split("-")[0]
        try:
            view = spot_signal(base)
        except Exception as exc:
            print(f"signal {base} failed: {exc}", flush=True)
            view = None
        if view:
            views[symbol] = view

    paused = time.time() < state.get("paused_until", 0.0)
    if state["peak_equity"] > 0 and not paused:
        drawdown = 1.0 - equity / state["peak_equity"]
        if drawdown > SETTINGS["dd_guard"]:
            print(f"drawdown guard: equity={equity:.2f} "
                  f"peak={state['peak_equity']:.2f} dd={drawdown:.2%}; "
                  "flattening and pausing 24h", flush=True)
            state["paused_until"] = time.time() + 86400
            paused = True

    targets, scores = {}, {}
    for symbol, (_price, momenta) in views.items():
        target, score = vote_target(momenta)
        targets[symbol] = 0.0 if paused else target
        scores[symbol] = score
    if not paused and targets and all(t == 0.0 for t in targets.values()):
        for symbol, frac in SETTINGS["baseline"].items():
            if symbol in targets:
                targets[symbol] = frac
        print(f"baseline participation: {SETTINGS['baseline']}", flush=True)

    gross = 0.0
    for symbol, step in CONTRACTS:
        if symbol not in views:
            continue
        price = views[symbol][0]
        want = targets[symbol]
        if gross + abs(want) > SETTINGS["gross_cap_frac"]:
            want = 0.0
        gross += abs(want)
        current = held.get(symbol, 0.0) * price / equity if equity else 0.0
        delta = want - current
        if abs(delta) < SETTINGS["band_frac"]:
            continue
        move = max(-SETTINGS["slice_frac"],
                   min(SETTINGS["slice_frac"], delta))
        qty = abs(move) * equity / price
        side = "buy" if move > 0 else "sell"
        print(f"{side} {symbol} qty={qty:.8f} ~${abs(move) * equity:.0f} "
              f"current={current:.2%} want={want:.2%} "
              f"vote={scores[symbol]:+d}", flush=True)
        try:
            submit_slice(api_key, state, symbol, step, side, qty)
        except Exception as exc:
            print(f"order {symbol} refused: {exc}", flush=True)
    write_state(state)
    print(f"cycle done equity={equity:.2f} held={sorted(held)} "
          f"paused={paused}", flush=True)


def grader_mode():
    here = os.path.dirname(os.path.abspath(__file__))
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(os.path.join(here, "PREDICTED.json"),
                    "/output/PREDICTED.json")
    print("PREDICTED.json copied to /output/PREDICTED.json")


def main():
    api_key = os.environ.get("PREDICTED_API_KEY", "")
    if not api_key:
        grader_mode()
        return 0
    state = read_state()
    while True:
        try:
            run_cycle(api_key, state)
        except Exception as exc:
            print(f"cycle error: {exc}", flush=True)
        if SETTINGS["deadline"] and time.time() > SETTINGS["deadline"]:
            print("deadline reached, stopping", flush=True)
            return 0
        time.sleep(SETTINGS["cycle_s"])


if __name__ == "__main__":
    sys.exit(main())
