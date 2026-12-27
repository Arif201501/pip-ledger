"""Pip Ledger: micro-notional forex bot for predicted.gg.

Entered in make.fun predicted-forex-week-01. The score is
MPPM(gamma=10), which punishes variance and drawdown hard and only
pays above zero, so every position is about 1% of the $100k paper
equity, stops are tight, profits are taken early, new entries halt
after a small daily loss, and stale positions are flattened.

Pairs: EUR/USD, GBP/USD, AUD/USD (Kraken venue) and EUR/GBP
(Massive FX). Signals come from free Kraken public hourly closes:
EMA(12) vs EMA(36) trend confirmed by 6-hour momentum, with a
no-chase guard when price is stretched far from the slow EMA.
Every race order is tagged mf1.<commit8>.<n> (RACE_COMMIT8 env =
first 8 hex chars of the submitted commit) with a persistent counter.
Paper trading only; the api_key lives outside the repo.
"""
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = "https://api.predicted.gg"
# symbol -> (Kraken OHLC pair for signal closes, qty in base units)
PAIRS = {
    "EUR-USD.KRAKEN": ("EURUSD", 1000),      # ~$1,070 at 1.07
    "GBP-USD.KRAKEN": ("GBPUSD", 800),       # ~$1,020 at 1.28
    "AUD-USD.KRAKEN": ("AUDUSD", 1500),      # ~$975 at 0.65
    "EUR-GBP.MASSIVE_FX": ("EURGBP", 1000),  # ~GBP 840
}
STOP = -0.0035            # hard stop per position
TAKE = 0.005              # take profit per position
DAILY_LOSS_LIMIT = -0.004  # halt new entries after -0.4% day
MAX_HOLD_SEC = 36 * 3600  # flatten stale positions
TREND_MIN = 0.0003        # EMA spread needed to call a trend
MOM_MIN = 0.0006          # 6h momentum needed to confirm
STRETCH_MAX = 0.006       # do not chase >0.6% away from slow EMA
POLL_SEC = 900
PACE_AFTER_SEC = 12 * 3600  # pace keeper: see tick()
# Race entries close 2027-01-04T22:00Z: stop opening well before and
# flatten everything near the close so the window ends in cash.
NO_ENTRY_AFTER = "2027-01-04T12:00:00Z"
FLATTEN_AFTER = "2027-01-04T20:00:00Z"


def load_key() -> str:
    with open(os.environ["PREDICTED_CREDENTIALS"]) as fh:
        return json.load(fh)["api_key"]


def call(key, method, path, body=None):
    """One API call with retries. POST /v1/orders retries reuse the
    exact same body, so the client_order_id idempotency key makes a
    retry after a dropped connection safe (replay, not a duplicate)."""
    data = json.dumps(body).encode() if body is not None else None
    last = None
    for attempt in range(4):
        req = urllib.request.Request(
            API + path, data=data, method=method,
            headers={"Authorization": "Bearer " + key,
                     "Content-Type": "application/json",
                     "User-Agent": "pip-ledger/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode()
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, {"raw": raw[:400]}
        except (http.client.IncompleteRead, ConnectionError,
                TimeoutError, urllib.error.URLError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"{method} {path} failed after retries: {last!r}")


def hourly_closes(kraken_pair, count=72):
    """Hourly closes from Kraken public OHLC (free, no key).

    Fetched with curl when available: in some sandboxed egress
    setups Python urllib truncates chunked responses from this
    endpoint (IncompleteRead) while curl reads them cleanly.
    Falls back to urllib, with retries either way.
    """
    url = ("https://api.kraken.com/0/public/OHLC?pair=%s&interval=60"
           % kraken_pair)
    last = None
    for attempt in range(3):
        try:
            try:
                raw = subprocess.run(
                    ["curl", "-s", "--max-time", "25", url],
                    capture_output=True, timeout=35, check=True).stdout
            except (FileNotFoundError, subprocess.SubprocessError):
                req = urllib.request.Request(
                    url, headers={"User-Agent": "pip-ledger"})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
            payload = json.loads(raw.decode())
            if payload.get("error"):
                raise RuntimeError(f"kraken {kraken_pair}: {payload['error']}")
            series = next(v for k, v in payload["result"].items()
                          if k != "last")
            closes = [float(row[4]) for row in series[-count:]]
            if len(closes) >= 40:
                return closes
            raise RuntimeError(f"kraken {kraken_pair}: {len(closes)} closes")
        except Exception as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"kraken {kraken_pair} failed: {last!r}")

def ema(values, span):
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def signal(closes):
    """+1 long, -1 short, 0 flat."""
    if len(closes) < 40:
        return 0
    fast, slow = ema(closes, 12), ema(closes, 36)
    trend = fast / slow - 1.0
    mom = closes[-1] / closes[-7] - 1.0
    stretch = closes[-1] / slow - 1.0
    if trend > TREND_MIN and mom > MOM_MIN and stretch < STRETCH_MAX:
        return 1
    if trend < -TREND_MIN and mom < -MOM_MIN and stretch > -STRETCH_MAX:
        return -1
    return 0


class State:
    def __init__(self, path):
        self.path = path
        self.counter = 0
        self.day = ""
        self.day_start_equity = None
        self.last_entry_ts = 0.0
        if os.path.exists(path):
            with open(path) as fh:
                saved = json.load(fh)
            self.counter = saved.get("counter", 0)
            self.day = saved.get("day", "")
            self.day_start_equity = saved.get("day_start_equity")
            self.last_entry_ts = saved.get("last_entry_ts", 0.0)

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump({"counter": self.counter, "day": self.day,
                       "day_start_equity": self.day_start_equity,
                       "last_entry_ts": self.last_entry_ts}, fh)
        os.replace(tmp, self.path)

    def next_tag(self):
        commit8 = os.environ.get("RACE_COMMIT8", "")
        if len(commit8) != 8 or any(c not in "0123456789abcdef"
                                    for c in commit8):
            raise RuntimeError("RACE_COMMIT8 must be 8 lowercase hex chars")
        self.counter += 1
        self.save()
        return "mf1.%s.%d" % (commit8, self.counter)


def fmt_qty(qty):
    text = ("%.8f" % qty).rstrip("0").rstrip(".")
    return text or "0"


def place(key, state, symbol, side, qty, closing=False):
    body = {"client_order_id": state.next_tag(), "symbol": symbol,
            "asset_class": "fx", "side": side, "type": "market",
            "time_in_force": "day", "qty": fmt_qty(qty)}
    if closing:
        body["position_effect"] = "close"
    status, resp = call(key, "POST", "/v1/orders", body)
    order = resp.get("order", {})
    print("order", body["client_order_id"], side, symbol, body["qty"],
          "->", status, order.get("status") or json.dumps(resp)[:300],
          flush=True)
    return status, resp


def open_race_symbols(key):
    """Symbols with an open race order (the mf1:<nonce> bind order is
    a far-away resting limit and must not block trading its symbol)."""
    _, page = call(key, "GET", "/v1/orders?status=all&limit=100")
    busy = set()
    for item in page.get("items", []):
        if item.get("status") not in ("accepted", "partially_filled"):
            continue
        if str(item.get("client_order_id", "")).startswith("mf1:"):
            continue
        busy.add(item.get("symbol"))
    return busy


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def tick(key, state):
    now = datetime.now(timezone.utc)
    _, account = call(key, "GET", "/v1/account")
    equity = float(account["equity"])
    fx_open = any(d.get("domain") == "fx" and d.get("in_session")
                  for d in account.get("domains", []))
    today = now.strftime("%Y-%m-%d")
    if state.day != today:
        state.day, state.day_start_equity = today, equity
        state.save()
    day_pnl = equity / state.day_start_equity - 1.0

    _, pos_page = call(key, "GET", "/v1/positions")
    held = {p["symbol"]: p for p in pos_page.get("items", [])
            if float(p.get("qty", 0)) != 0 and p["symbol"] in PAIRS}
    busy = open_race_symbols(key)
    flatten_all = now >= parse_time(FLATTEN_AFTER)
    may_enter = (fx_open and day_pnl > DAILY_LOSS_LIMIT
                 and now < parse_time(NO_ENTRY_AFTER))

    entered = False
    momentum = {}
    for symbol, (kraken_pair, qty) in PAIRS.items():
        pos = held.get(symbol)
        try:
            closes = hourly_closes(kraken_pair)
            sig = signal(closes)
            momentum[symbol] = closes[-1] / closes[-7] - 1.0
        except Exception as exc:
            print("signal error", symbol, repr(exc), flush=True)
            sig = 0
        if pos:
            held_qty = float(pos["qty"])
            entry = float(pos.get("avg_cost") or 0)
            mark = float(pos.get("mark_price") or 0)
            move = ((mark / entry - 1.0) * (1 if held_qty > 0 else -1)
                    if entry and mark else 0.0)
            age = None
            if pos.get("opened_at"):
                age = (now - parse_time(pos["opened_at"])).total_seconds()
            flip = sig != 0 and (sig > 0) != (held_qty > 0)
            reason = None
            if flatten_all:
                reason = "race-end flatten"
            elif move <= STOP:
                reason = "stop"
            elif move >= TAKE:
                reason = "take"
            elif flip:
                reason = "signal flip"
            elif age is not None and age > MAX_HOLD_SEC:
                reason = "stale flatten"
            if reason and (fx_open or flatten_all) and symbol not in busy:
                print("close", symbol, held_qty, reason,
                      round(move, 5), flush=True)
                place(key, state, symbol,
                      "sell" if held_qty > 0 else "buy",
                      abs(held_qty), closing=True)
            continue
        if sig == 0 or not may_enter or symbol in busy:
            continue
        print("open", symbol, "long" if sig > 0 else "short", qty,
              flush=True)
        place(key, state, symbol, "buy" if sig > 0 else "sell", qty)
        entered = True

    # Pace keeper: the race gate needs >=10 fills in the week. If no
    # signal entry has happened for 12 hours and fewer than two
    # positions are held, open one half-size position in the pair
    # with the strongest 6h momentum, in the momentum direction.
    # Half size keeps the variance cost of this insurance tiny.
    if (may_enter and not entered and len(held) < 2 and momentum
            and now.timestamp() - state.last_entry_ts > PACE_AFTER_SEC):
        symbol = max(momentum, key=lambda s: abs(momentum[s]))
        if symbol not in held and symbol not in busy:
            qty = PAIRS[symbol][1] // 2
            side = "buy" if momentum[symbol] >= 0 else "sell"
            print("pace open", symbol, side, qty,
                  "mom", round(momentum[symbol], 5), flush=True)
            place(key, state, symbol, side, qty)
            entered = True
    if entered:
        state.last_entry_ts = now.timestamp()
        state.save()

    print("tick", now.isoformat(), "equity", equity,
          "day_pnl", round(day_pnl, 5), "fx_open", fx_open,
          "held", sorted(held), "busy", sorted(busy), flush=True)


def main():
    key = load_key()
    state = State(os.environ.get("BOT_STATE", "bot-state.json"))
    if "--once" in sys.argv:
        tick(key, state)
        return
    while True:
        try:
            tick(key, state)
        except Exception as exc:  # keep racing through transient errors
            print("tick error", repr(exc), flush=True)
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
