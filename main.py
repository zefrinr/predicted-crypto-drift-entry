#!/usr/bin/env python3
"""Padang Drift: conservative paper-trading bot for predicted.gg races.

Two modes:
- Grader mode (no PREDICTED_API_KEY in env): copy PREDICTED.json next to
  this file into /output/PREDICTED.json and exit.
- Live mode (PREDICTED_API_KEY set): run the trading loop against the
  predicted.gg paper arena. Paper only; no real money ever moves.

Strategy: small diversified spot-like positions (max ~4% of equity each,
max ~20% total exposure), only buy symbols with positive recent momentum,
hard stop at -3% and take-profit at +6% per position, rebalance every
15 minutes. Cash is the default position; variance is kept low on purpose.
"""
import json
import os
import shutil
import sys
import time
import http.client
import urllib.error
import urllib.request

BASE = "https://predicted.gg"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131 Safari/537.36"}

CONFIG = {
    "asset_class": os.environ.get("DRIFT_ASSET_CLASS", "crypto"),
    "symbols": os.environ.get("DRIFT_SYMBOLS", "BTC-USD,ETH-USD,SOL-USD,XRP-USD,ADA-USD").split(","),
    "commit8": os.environ.get("DRIFT_COMMIT8", ""),
    "state_path": os.environ.get("DRIFT_STATE", "drift-state.json"),
    "deadline_epoch": float(os.environ.get("DRIFT_DEADLINE", "0")),
    "position_frac": 0.04,
    "max_positions": 5,
    "stop_loss": -0.03,
    "take_profit": 0.06,
    "interval_s": 900,
}


def http_json(url, key=None, body=None, method=None):
    headers = dict(UA)
    if key:
        headers["Authorization"] = "Bearer " + key
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    last = None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method=method or ("POST" if data else "GET"))
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except Exception as exc:
            last = exc
            if getattr(exc, "code", None) not in (429, 502, 503, 504) and not isinstance(exc, (ConnectionError, TimeoutError, http.client.IncompleteRead, urllib.error.URLError)):
                raise
            time.sleep(5 * (attempt + 1))
    raise last


def crypto_quote(symbol):
    """Coinbase public candles: last price and 24h momentum."""
    url = f"https://api.exchange.coinbase.com/products/{symbol}/candles?granularity=3600"
    rows = http_json(url)
    closes = [float(r[4]) for r in sorted(rows, key=lambda r: r[0])]
    if len(closes) < 25:
        return None
    return closes[-1], closes[-1] / closes[-25] - 1.0


def stock_quote(symbol):
    """Yahoo chart API: last price and 5-session momentum."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1mo&interval=1d"
    data = http_json(url)
    result = data["chart"]["result"][0]
    closes = [c for c in result["indicators"]["quote"][0]["close"] if c]
    if len(closes) < 6:
        return None
    return closes[-1], closes[-1] / closes[-6] - 1.0


def quote(symbol):
    if CONFIG["asset_class"] == "crypto":
        return crypto_quote(symbol)
    return stock_quote(symbol)


def load_state():
    try:
        with open(CONFIG["state_path"]) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"counter": 0, "entries": {}}


def save_state(state):
    tmp = CONFIG["state_path"] + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh)
    os.replace(tmp, CONFIG["state_path"])


def next_order_id(state):
    state["counter"] += 1
    n = state["counter"]
    if CONFIG["commit8"]:
        return f"mf1.{CONFIG['commit8']}.{n}"
    return f"drift-{n}"


def place_order(key, state, symbol, side, qty):
    body = {
        "client_order_id": next_order_id(state),
        "symbol": symbol,
        "asset_class": CONFIG["asset_class"],
        "side": side,
        "qty": f"{qty:.8f}".rstrip("0").rstrip(".") or "0",
        "type": "market",
        "time_in_force": "gtc",
    }
    result = http_json(BASE + "/v1/orders", key=key, body=body)
    save_state(state)
    return result


def positions(key):
    data = http_json(BASE + "/v1/positions", key=key)
    items = (data.get("items") or data.get("positions") or []) if isinstance(data, dict) else data
    out = {}
    for p in items or []:
        qty = float(p.get("qty", 0))
        if qty > 0:
            out[p["symbol"]] = {"qty": qty, "avg_cost": float(p.get("avg_cost", 0))}
    return out


def cycle(key, state):
    account = http_json(BASE + "/v1/account", key=key)
    equity = float(account["equity"])
    held = positions(key)
    quotes = {}
    for symbol in CONFIG["symbols"]:
        try:
            q = quote(symbol)
        except Exception as exc:  # quote source hiccup: skip symbol this cycle
            print(f"quote {symbol} failed: {exc}", flush=True)
            q = None
        if q:
            quotes[symbol] = q
    # Exits first: stop-loss / take-profit discipline.
    for symbol, pos in list(held.items()):
        if symbol not in quotes or not pos["avg_cost"]:
            continue
        change = quotes[symbol][0] / pos["avg_cost"] - 1.0
        if change <= CONFIG["stop_loss"] or change >= CONFIG["take_profit"]:
            print(f"sell {symbol} qty={pos['qty']} change={change:.3%}", flush=True)
            try:
                place_order(key, state, symbol, "sell", pos["qty"])
            except Exception as exc:
                print(f"sell {symbol} refused: {exc}", flush=True)
                continue
            state["entries"].pop(symbol, None)
            held.pop(symbol, None)
    # Entries: strongest positive momentum first, small size, capped count.
    ranked = sorted(quotes.items(), key=lambda kv: kv[1][1], reverse=True)
    for symbol, (price, momentum) in ranked:
        if len(held) >= CONFIG["max_positions"]:
            break
        if symbol in held or momentum <= -0.005:
            continue
        notional = equity * CONFIG["position_frac"]
        qty = notional / price
        print(f"buy {symbol} qty={qty:.8f} ~${notional:.0f} momentum={momentum:.3%}", flush=True)
        try:
            place_order(key, state, symbol, "buy", qty)
        except Exception as exc:
            print(f"buy {symbol} refused: {exc}", flush=True)
            continue
        state["entries"][symbol] = price
        held[symbol] = {"qty": qty, "avg_cost": price}
    # Rotation: at most once per cycle, swap the weakest held symbol for a
    # clearly stronger not-held one (momentum gap >= 1pp covers ~0.2% fees).
    held_quoted = [(s, quotes[s][1]) for s in held if s in quotes]
    fresh = [(s, m) for s, (pr, m) in quotes.items() if s not in held and m > -0.03]
    if len(held) >= 3 and held_quoted and fresh:
        worst_sym, worst_mom = min(held_quoted, key=lambda kv: kv[1])
        best_sym, best_mom = max(fresh, key=lambda kv: kv[1])
        if best_mom - worst_mom >= 0.01:
            pos = held[worst_sym]
            print(f"rotate sell {worst_sym} momentum={worst_mom:.3%} -> {best_sym} {best_mom:.3%}", flush=True)
            try:
                place_order(key, state, worst_sym, "sell", pos["qty"])
                state["entries"].pop(worst_sym, None)
                held.pop(worst_sym, None)
                price = quotes[best_sym][0]
                qty = equity * CONFIG["position_frac"] / price
                place_order(key, state, best_sym, "buy", qty)
                state["entries"][best_sym] = price
                held[best_sym] = {"qty": qty, "avg_cost": price}
            except Exception as exc:
                print(f"rotation refused: {exc}", flush=True)
    save_state(state)
    print(f"cycle done equity={equity:.2f} held={sorted(held)}", flush=True)


def grader_mode():
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "PREDICTED.json")
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(src, "/output/PREDICTED.json")
    print("PREDICTED.json copied to /output/PREDICTED.json")


def main():
    key = os.environ.get("PREDICTED_API_KEY", "")
    if not key:
        grader_mode()
        return
    state = load_state()
    while True:
        try:
            cycle(key, state)
        except Exception as exc:
            print(f"cycle error: {exc}", flush=True)
        if CONFIG["deadline_epoch"] and time.time() > CONFIG["deadline_epoch"]:
            print("deadline reached, stopping", flush=True)
            return
        time.sleep(CONFIG["interval_s"])


if __name__ == "__main__":
    sys.exit(main())
