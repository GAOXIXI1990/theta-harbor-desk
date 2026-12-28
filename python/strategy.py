"""Theta Harbor Desk: defined-risk long-premium options, paper only.

Race: make.fun predicted-options-all-week-01 on predicted.gg.
Scoring is annualized MPPM(gamma=10) over five NYSE sessions, which
punishes variance hard, so this bot buys a small basket of options
and nothing else:

- Long premium only. It never sells an option it does not already
  hold, so the worst case on every leg is the premium paid.
- Two venues, both asset_class "option": Deribit BTC/ETH USDC
  options (24/7, quoted from Deribit's public ticker API) and US
  listed options on SPY/QQQ/AAPL/MSFT/NVDA (NYSE regular session
  only, spot and momentum from Yahoo's public chart API, premium
  capped by the limit price on every buy).
- Total premium at risk is capped near 1.8% of the $100k paper
  equity, spread over a dozen contracts so no single expiry or
  underlying decides the week.
- A leg up 90% is sold; a leg down 55% is sold. Everything still
  open is sold into the last NYSE session before the deadline.
- Every race order is tagged mf1.<commit8>.<n> with n persisted
  across restarts, so idempotency keys never repeat.

Run: CT_API_KEY=... RACE_COMMIT8=<8 hex> python3 python/strategy.py
"""

import datetime as dt
import json
import math
import os
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

API = os.environ.get("CT_API_URL", "https://predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "")
TICK_SEC = int(os.environ.get("TICK_SEC", "300"))
FLATTEN_AT = os.environ.get("FLATTEN_AT", "2027-01-04T20:30:00Z")
STATE_FILE = Path(os.environ.get(
    "STATE_FILE",
    str(Path(__file__).resolve().parents[2] / "bot-state.json")))

MAX_PREMIUM_TOTAL = 1800.0     # dollars of premium across all legs
DERIBIT_TARGET = 130.0         # premium aimed at per Deribit leg
TAKE_PROFIT = 0.90             # sell a leg up this fraction
STOP_LOSS = -0.55              # sell a leg down this fraction
US_EXPIRY = "270115"           # 2027-01-15, after the deadline
DERIBIT_EXPIRY = "29JAN27"
NYSE_HOLIDAYS = {"2027-01-01"}

# underlying -> (strike step, buy limit cap in premium points)
US_NAMES = {
    "SPY": (5.0, 2.50),
    "QQQ": (5.0, 2.50),
    "AAPL": (5.0, 2.00),
    "MSFT": (5.0, 2.00),
    "NVDA": (2.5, 1.50),
}


def stamp():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(*parts):
    print(stamp(), *parts, flush=True)


def curl_json(url, payload=None, auth=False, method=None):
    """One HTTP call through curl; returns (status, parsed json)."""
    args = ["curl", "-s", "-w", "\n%{http_code}", "-A", "Mozilla/5.0",
            "-m", "40", "-H", "Accept: application/json"]
    if auth:
        args += ["-H", "Authorization: Bearer " + KEY]
    if method:
        args += ["-X", method]
    if payload is not None:
        args += ["-H", "Content-Type: application/json",
                 "-d", json.dumps(payload)]
    args.append(url)
    out = subprocess.run(args, capture_output=True, text=True, timeout=60)
    text, _, code = out.stdout.rpartition("\n")
    try:
        doc = json.loads(text) if text.strip() else {}
    except ValueError:
        doc = {"error": text[:300]}
    return int(code or 0), doc


def api(path, payload=None, method=None):
    return curl_json(API + path, payload=payload, auth=True, method=method)


class Desk:
    """Persisted order counter plus per-leg ladder state."""

    def __init__(self):
        self.state = {"n": 0, "legs": {}}
        if STATE_FILE.exists():
            try:
                saved = json.loads(STATE_FILE.read_text())
                if isinstance(saved, dict):
                    self.state.update(saved)
            except ValueError:
                pass

    def save(self):
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(self.state, indent=1))

    def next_tag(self):
        self.state["n"] = int(self.state.get("n", 0)) + 1
        self.save()
        return "mf1.%s.%d" % (COMMIT8, self.state["n"])

    def leg(self, name):
        return self.state["legs"].setdefault(
            name, {"symbol": None, "steps": 0, "done": False,
                   "order_id": None, "placed_at": None})


# ---------------------------------------------------------------- signals

def deribit_ticker(instrument):
    """Best bid/ask/mark/index for one Deribit option, or None."""
    url = ("https://www.deribit.com/api/v2/public/ticker?instrument_name="
           + urllib.parse.quote(instrument))
    status, doc = curl_json(url)
    result = doc.get("result") or {}
    if status != 200 or not result.get("best_ask_price"):
        return None
    return {
        "bid": float(result["best_bid_price"]),
        "ask": float(result["best_ask_price"]),
        "mark": float(result.get("mark_price") or 0),
        "index": float(result.get("index_price") or 0),
    }


def yahoo_spot(symbol):
    """Latest price and 10-session momentum for a US underlying."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + symbol + "?range=1mo&interval=1d")
    status, doc = curl_json(url)
    try:
        result = doc["chart"]["result"][0]
        closes = [c for c in result["indicators"]["quote"][0]["close"]
                  if c]
        spot = float(result["meta"]["regularMarketPrice"])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    if status != 200 or spot <= 0 or len(closes) < 11:
        return None
    momentum = closes[-1] / closes[-11] - 1.0
    return {"spot": spot, "momentum": momentum}


# ------------------------------------------------------------- symbol maths

def round_up(value, step):
    return math.ceil(value / step) * step


def round_down(value, step):
    return math.floor(value / step) * step


def occ_symbol(underlying, expiry_yymmdd, kind, strike):
    """OCC name, e.g. SPY270115C00780000 for the SPY 780 call."""
    letter = "C" if kind == "call" else "P"
    return "%s%s%s%08d" % (underlying, expiry_yymmdd, letter,
                           int(round(strike * 1000)))


def deribit_symbol(coin, strike, kind):
    letter = "C" if kind == "call" else "P"
    return "%s_USDC-%s-%d-%s" % (coin, DERIBIT_EXPIRY, int(strike), letter)


def deribit_qty(ask, step, minimum, maximum):
    """Coin quantity that spends about DERIBIT_TARGET of premium."""
    if ask <= 0:
        return 0.0
    raw = DERIBIT_TARGET / ask
    qty = round(raw / step) * step
    qty = max(minimum, min(maximum, qty))
    return round(qty, 4)


def spread_ok(bid, ask):
    """Venue refuses spreads over 10% of mid (<= $0.10 always ok)."""
    if bid <= 0 or ask <= 0 or ask < bid:
        return False
    mid = (bid + ask) / 2.0
    return (ask - bid) <= max(0.10, 0.10 * mid)


def exit_decision(avg_cost, mark):
    """'sell' when a long leg hits the profit or loss rail."""
    if avg_cost <= 0 or mark <= 0:
        return None
    change = mark / avg_cost - 1.0
    if change >= TAKE_PROFIT or change <= STOP_LOSS:
        return "sell"
    return None


def nyse_open(now=None):
    """Regular session: Mon-Fri 14:30-21:00 UTC in winter (EST)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.weekday() >= 5:
        return False
    if now.strftime("%Y-%m-%d") in NYSE_HOLIDAYS:
        return False
    minutes = now.hour * 60 + now.minute
    return 14 * 60 + 30 <= minutes < 21 * 60


def premium_spent(positions):
    """Dollars of premium currently held, from position cost basis."""
    total = 0.0
    for pos in positions:
        qty = abs(float(pos.get("qty") or 0))
        avg = float(pos.get("avg_cost") or 0)
        mult = 100.0 if is_us_option(pos.get("symbol", "")) else 1.0
        total += qty * avg * mult
    return total


def is_us_option(symbol):
    return "_USDC-" not in symbol


# ----------------------------------------------------------------- orders

def place(desk, symbol, side, qty, limit_price=None):
    """One tagged option order; sells only ever close a long leg."""
    body = {
        "client_order_id": desk.next_tag(),
        "symbol": symbol,
        "asset_class": "option",
        "side": side,
        "type": "limit" if limit_price is not None else "market",
        "qty": ("%g" % qty),
        "time_in_force": "day",
        "extended_hours": False,
    }
    if limit_price is not None:
        body["limit_price"] = ("%g" % limit_price)
    status, doc = api("/v1/orders", payload=body)
    order = doc.get("order") or {}
    log("order", body["client_order_id"], side, symbol, "qty", body["qty"],
        "limit", body.get("limit_price"), "->", status,
        order.get("status") or doc.get("code") or doc.get("message"))
    return status, order


def cancel(order_id):
    if not order_id:
        return
    status, doc = api("/v1/orders/" + order_id, method="DELETE")
    log("cancel", order_id, "->", status,
        (doc.get("order") or {}).get("status") or doc.get("code"))


def open_positions():
    status, doc = api("/v1/positions")
    if status != 200:
        log("positions read failed", status, doc.get("code"))
        return []
    return [p for p in doc.get("items", [])
            if float(p.get("qty") or 0) != 0]


def instrument_tradable(symbol):
    status, doc = api("/v1/instruments/"
                      + urllib.parse.quote(symbol, safe=""))
    return status == 200 and doc.get("status") == "active"


# -------------------------------------------------------------- leg plans
# Each leg is (name, venue, builder). Builders return
# (symbol, qty, limit_price) or None when their signal is missing,
# so a dead feed means no order rather than a blind one.

def deribit_legs():
    plans = []
    specs = [
        # name, coin, kind, strike offset, strike step, qty step, min, max
        ("btc-call", "BTC", "call", 1.10, 5000.0, 0.01, 0.01, 0.20),
        ("btc-put", "BTC", "put", 0.90, 5000.0, 0.01, 0.01, 0.20),
        ("eth-call", "ETH", "call", 1.12, 200.0, 0.1, 0.1, 4.0),
        ("eth-put", "ETH", "put", 0.88, 200.0, 0.1, 0.1, 4.0),
    ]
    for name, coin, kind, offset, kstep, qstep, qmin, qmax in specs:
        def build(coin=coin, kind=kind, offset=offset, kstep=kstep,
                  qstep=qstep, qmin=qmin, qmax=qmax):
            probe = deribit_ticker(deribit_symbol(
                coin, kstep * 10, kind))
            if not probe or probe["index"] <= 0:
                return None
            target = probe["index"] * offset
            strike = (round_up(target, kstep) if kind == "call"
                      else round_down(target, kstep))
            symbol = deribit_symbol(coin, strike, kind)
            quote = deribit_ticker(symbol)
            if not quote or not spread_ok(quote["bid"], quote["ask"]):
                log("deribit quote unusable", symbol, quote)
                return None
            qty = deribit_qty(quote["ask"], qstep, qmin, qmax)
            if qty <= 0 or qty * quote["ask"] > DERIBIT_TARGET * 1.8:
                return None
            tick = 5.0 if coin == "BTC" else 0.2
            limit = round(round_up(quote["ask"] * 1.02, tick), 2)
            log("signal", symbol, "index", round(quote["index"], 2),
                "bid", quote["bid"], "ask", quote["ask"], "qty", qty)
            return symbol, qty, limit
        plans.append((name, "deribit", build))
    return plans


def us_leg(name, underlying, kind, offset):
    step, cap = US_NAMES[underlying]

    def build(steps_out=0):
        signal = yahoo_spot(underlying)
        if not signal:
            log("yahoo signal missing", underlying)
            return None
        move = offset + 0.01 * steps_out
        target = signal["spot"] * (1 + move if kind == "call"
                                   else 1 - move)
        strike = (round_up(target, step) if kind == "call"
                  else round_down(target, step))
        for _ in range(6):
            symbol = occ_symbol(underlying, US_EXPIRY, kind, strike)
            if instrument_tradable(symbol):
                log("signal", symbol, "spot", signal["spot"],
                    "momentum10", round(signal["momentum"], 4),
                    "limit cap", cap)
                return symbol, 1, cap
            strike += step if kind == "call" else -step
        log("no listed strike found", underlying, kind)
        return None
    return (name, "us", build)


def us_legs():
    """Directional leg per name, plus index puts as a hedge."""
    plans = []
    for underlying in US_NAMES:
        signal = yahoo_spot(underlying)
        kind = "call"
        if signal and signal["momentum"] < -0.02:
            kind = "put"
        plans.append(us_leg(underlying.lower() + "-directional",
                            underlying, kind, 0.025))
    plans.append(us_leg("spy-hedge-put", "SPY", "put", 0.045))
    plans.append(us_leg("qqq-hedge-put", "QQQ", "put", 0.045))
    plans.append(us_leg("nvda-far-call", "NVDA", "call", 0.07))
    return plans


# ------------------------------------------------------------------- tick

def close_position(desk, pos, reason):
    qty = float(pos.get("qty") or 0)
    if qty <= 0:
        return
    log("closing", pos["symbol"], "qty", qty, reason)
    place(desk, pos["symbol"], "sell", qty)


def manage_exits(desk, positions):
    for pos in positions:
        avg = float(pos.get("avg_cost") or 0)
        mark = float(pos.get("mark_price") or 0)
        if exit_decision(avg, mark) == "sell":
            close_position(desk, pos,
                           "rail avg=%s mark=%s" % (avg, mark))


def try_open_leg(desk, name, venue, build, held, spent):
    leg = desk.leg(name)
    if leg["done"] or leg["symbol"] in held:
        leg["done"] = True
        desk.save()
        return spent
    if venue == "us" and not nyse_open():
        return spent
    if spent >= MAX_PREMIUM_TOTAL:
        log("premium budget full", round(spent, 2))
        return spent
    if leg["order_id"]:
        # A resting limit from an earlier tick: give it two ticks,
        # then cancel and step the strike further out of the money.
        age = time.time() - float(leg["placed_at"] or 0)
        if age < 2 * TICK_SEC:
            return spent
        cancel(leg["order_id"])
        leg["order_id"] = None
        leg["steps"] = int(leg["steps"]) + 1
        if leg["steps"] > 4:
            leg["done"] = True
            log("leg gave up after ladder", name)
        desk.save()
        return spent
    built = build(int(leg["steps"])) if venue == "us" else build()
    if not built:
        return spent
    symbol, qty, limit = built
    if symbol in held:
        leg["symbol"] = symbol
        leg["done"] = True
        desk.save()
        return spent
    status, order = place(desk, symbol, "buy", qty, limit_price=limit)
    leg["symbol"] = symbol
    if order.get("status") == "filled":
        leg["done"] = True
        spent += qty * float(order.get("avg_fill_price")
                             or order.get("filled_avg_price") or limit) \
            * (100.0 if venue == "us" else 1.0)
    elif order.get("id") and status < 300:
        leg["order_id"] = order["id"]
        leg["placed_at"] = time.time()
    desk.save()
    return spent


def one_tick(desk):
    positions = open_positions()
    held = {p["symbol"] for p in positions}
    spent = premium_spent(positions)
    log("tick positions", len(positions), "premium held",
        round(spent, 2), "nyse_open", nyse_open())
    if stamp() >= FLATTEN_AT:
        for pos in positions:
            if is_us_option(pos["symbol"]) and not nyse_open():
                log("flatten waits for NYSE", pos["symbol"])
                continue
            close_position(desk, pos, "flatten before deadline")
        return
    manage_exits(desk, positions)
    positions = open_positions()
    held = {p["symbol"] for p in positions}
    spent = premium_spent(positions)
    for name, venue, build in deribit_legs() + us_legs():
        spent = try_open_leg(desk, name, venue, build, held, spent)
        positions = open_positions()
        held = {p["symbol"] for p in positions}
        spent = max(spent, premium_spent(positions))


def main():
    if not KEY or len(COMMIT8) != 8:
        print("CT_API_KEY and RACE_COMMIT8 (8 hex) are required",
              file=sys.stderr)
        return 2
    desk = Desk()
    log("theta-harbor-desk start commit8", COMMIT8,
        "counter", desk.state.get("n"), "flatten", FLATTEN_AT,
        "tick", TICK_SEC)
    while True:
        try:
            one_tick(desk)
        except Exception as exc:  # keep the desk alive through a blip
            log("tick error", repr(exc))
        time.sleep(TICK_SEC)


if __name__ == "__main__":
    sys.exit(main())
