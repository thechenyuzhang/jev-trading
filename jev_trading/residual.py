"""R_residual: market-neutral-ish residual stat-arb shadow (crypto, paper only).

Stanford stat-arb lessons (Guijarro-Ordonez/Pelger/Zanotti, Mgmt Sci 2026; Attention Factors 2025;
Li/Papanicolaou rank-space 2024): trade *residuals* after stripping common factors, judge strictly
net of costs, and keep turnover low. This is a deliberately simple, non-neural version:

  * Basket: top-N Coinbase USD spot names by 24h quote volume (stables / pegged excluded),
    frozen at process start. BTC-USD and ETH-USD are the factors and are never traded.
  * Prices: one bulk public call per tick (Coinbase Advanced /market/products), last trade price.
  * Bars: 60s closes (forward-filled). Signals are evaluated only at bar close (<= 1x/min).
  * Per coin, rolling OLS (no intercept) of 1-min returns on BTC and ETH returns over
    `beta_window` bars -> residual e_t = r_i - b_btc*r_btc - b_eth*r_eth.
  * z = sum(e over last `z_window` bars) / (std(e over beta window) * sqrt(z_window)).
  * Entry: |z| >= entry_z -> fade (z>0 => short, z<0 => long), largest |z| first,
    at most `max_entries_per_bar` new names per bar, `max_positions` open, fixed small size.
  * Exit: |z| <= exit_z after min_hold, OR time stop max_hold, OR blow-out stop |z| >= stop_z
    after min_hold. Per-symbol cooldown after an exit.
  * Fills cross a synthetic spread (from the main quote cache when fresh, else default) and pay the
    same per-side cost scenarios as every other ledger.
"""
from __future__ import annotations

import math
import random
import time
from typing import Any

from .httputil import http_json
from .paper import Portfolio

ADV_PRODUCTS_URL = "https://api.coinbase.com/api/v3/brokerage/market/products"

STABLE_OR_PEGGED = {
    "USDT", "USDC", "DAI", "PYUSD", "EURC", "GUSD", "TUSD", "FDUSD", "USD1", "USDS", "USDE",
    "PAXG", "XAUT", "WBTC", "CBBTC", "CBETH", "WETH", "STETH", "LSETH", "RLUSD", "GYEN", "EUROC",
}

FACTORS = ("BTC-USD", "ETH-USD")


def select_basket(n: int = 30, *, timeout: float = 15.0) -> list[str]:
    """Top-n USD spot names by approximate 24h quote volume, stables/pegged excluded, factors excluded."""
    raw = http_json(f"{ADV_PRODUCTS_URL}?product_type=SPOT&limit=1000", timeout=timeout)
    rows = []
    for p in raw.get("products") or []:
        try:
            if p.get("quote_currency_id") != "USD" or p.get("product_type") != "SPOT":
                continue
            if p.get("trading_disabled") or p.get("is_disabled") or p.get("status") != "online":
                continue
            if p.get("cancel_only") or p.get("limit_only") or p.get("post_only") or p.get("view_only"):
                continue
            base = str(p.get("base_currency_id") or "").upper()
            pid = str(p.get("product_id"))
            if base in STABLE_OR_PEGGED or pid in FACTORS:
                continue
            vol = float(p.get("approximate_quote_24h_volume") or 0)
            if vol <= 0:
                continue
            rows.append((vol, pid))
        except (TypeError, ValueError):
            continue
    rows.sort(reverse=True)
    return [pid for _, pid in rows[:n]]


def fetch_prices(symbols: list[str], *, timeout: float = 10.0) -> dict[str, float]:
    """Bulk last-trade prices via Coinbase Advanced public endpoint (chunks of 50 ids)."""
    out: dict[str, float] = {}
    for k in range(0, len(symbols), 50):
        chunk = symbols[k : k + 50]
        qs = "&".join(f"product_ids={s}" for s in chunk)
        raw = http_json(f"{ADV_PRODUCTS_URL}?{qs}", timeout=timeout)
        for p in raw.get("products") or []:
            try:
                px = float(p.get("price") or 0)
            except (TypeError, ValueError):
                continue
            if px > 0:
                out[str(p.get("product_id"))] = px
    return out


def _std(xs: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    m = sum(xs) / n
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))


def ols2(y: list[float], x1: list[float], x2: list[float]) -> tuple[float, float]:
    """No-intercept OLS y ~ b1*x1 + b2*x2 (falls back to 1-factor if collinear)."""
    s11 = sum(a * a for a in x1)
    s22 = sum(b * b for b in x2)
    s12 = sum(a * b for a, b in zip(x1, x2))
    s1y = sum(a * c for a, c in zip(x1, y))
    s2y = sum(b * c for b, c in zip(x2, y))
    det = s11 * s22 - s12 * s12
    if s11 > 0 and s22 > 0 and det > 1e-12 * s11 * s22:
        b1 = (s22 * s1y - s12 * s2y) / det
        b2 = (s11 * s2y - s12 * s1y) / det
        return b1, b2
    if s11 > 0:
        return s1y / s11, 0.0
    return 0.0, 0.0


class ResidualStatArb:
    def __init__(self, basket: list[str], params: dict[str, Any] | None = None) -> None:
        p = dict(params or {})
        self.basket = list(basket)
        self.symbols = list(FACTORS) + [s for s in self.basket if s not in FACTORS]
        self.bar_sec = float(p.get("bar_sec", 60))
        self.beta_window = int(p.get("beta_window_bars", 120))
        self.z_window = int(p.get("z_window_bars", 15))
        self.min_bars = int(p.get("min_bars", self.beta_window))
        self.entry_z = float(p.get("entry_z", 2.0))
        self.exit_z = float(p.get("exit_z", 0.5))
        self.stop_z = float(p.get("stop_z", 4.5))
        self.min_hold_sec = float(p.get("min_hold_sec", 300))
        self.max_hold_sec = float(p.get("max_hold_sec", 3600))
        self.cooldown_sec = float(p.get("cooldown_sec", 900))
        self.max_positions = int(p.get("max_positions", 8))
        self.max_entries_per_bar = int(p.get("max_entries_per_bar", 2))
        self.size_usd = float(p.get("size_usd", 100))
        self.default_half_spread_bps = float(p.get("default_half_spread_bps", 3.0))
        self.max_spread_bps = float(p.get("max_spread_bps", 25.0))
        self.max_ffill_bars = int(p.get("max_ffill_bars", 3))
        self.cur_bar: int | None = None
        self.cur_last: dict[str, float] = {}
        self.closes: dict[str, list[float | None]] = {s: [] for s in self.symbols}
        self.last_px: dict[str, float] = {}
        self.ffill_age: dict[str, int] = {s: 0 for s in self.symbols}
        self.bars_closed = 0
        self.last_z: dict[str, float] = {}
        self.last_beta: dict[str, tuple[float, float]] = {}

    # ---- data ----
    def update(self, now_ts: float, prices: dict[str, float]) -> bool:
        """Feed latest prices. Returns True when a bar just closed (signals refreshed)."""
        bar = int(now_ts // self.bar_sec)
        closed = False
        if self.cur_bar is None:
            self.cur_bar = bar
        elif bar != self.cur_bar:
            self._close_bar()
            self.cur_bar = bar
            closed = True
        for s, px in prices.items():
            if s in self.closes and px and px > 0:
                self.cur_last[s] = float(px)
                self.last_px[s] = float(px)
        if closed:
            self._compute()
        return closed

    def _close_bar(self) -> None:
        keep = self.beta_window + 2
        for s in self.symbols:
            px = self.cur_last.get(s)
            if px is None:
                self.ffill_age[s] = self.ffill_age.get(s, 0) + 1
                prev = self.closes[s][-1] if self.closes[s] else None
                px = prev if (prev is not None and self.ffill_age[s] <= self.max_ffill_bars) else None
            else:
                self.ffill_age[s] = 0
            self.closes[s].append(px)
            if len(self.closes[s]) > keep:
                del self.closes[s][: len(self.closes[s]) - keep]
        self.cur_last = {}
        self.bars_closed += 1

    def _rets(self, s: str) -> list[float] | None:
        c = self.closes.get(s) or []
        if len(c) < self.beta_window + 1:
            return None
        w = c[-(self.beta_window + 1) :]
        if any(x is None or x <= 0 for x in w):
            return None
        return [math.log(w[k] / w[k - 1]) for k in range(1, len(w))]

    def _compute(self) -> None:
        self.last_z = {}
        if self.bars_closed < self.min_bars:
            return
        rb = self._rets(FACTORS[0])
        re = self._rets(FACTORS[1])
        if rb is None or re is None:
            return
        for s in self.basket:
            r = self._rets(s)
            if r is None:
                continue
            b1, b2 = ols2(r, rb, re)
            e = [r[k] - b1 * rb[k] - b2 * re[k] for k in range(len(r))]
            sig = _std(e)
            if sig <= 0:
                continue
            z = sum(e[-self.z_window :]) / (sig * math.sqrt(self.z_window))
            self.last_z[s] = z
            self.last_beta[s] = (b1, b2)

    # ---- execution ----
    def _quote(self, s: str, snaps: dict[str, dict[str, Any]]) -> tuple[float, float, float, float] | None:
        px = self.last_px.get(s)
        if not px:
            return None
        hs = self.default_half_spread_bps
        snap = snaps.get(s) or {}
        try:
            if snap.get("spread_bps") is not None and not snap.get("error"):
                hs = max(hs, float(snap["spread_bps"]) / 2.0)
        except (TypeError, ValueError):
            pass
        if 2 * hs > self.max_spread_bps:
            return None
        return px, px * (1 - hs / 1e4), px * (1 + hs / 1e4), hs

    def step(
        self,
        book: Portfolio,
        now_ts: float,
        snaps: dict[str, dict[str, Any]],
        state: dict[str, dict[str, Any]],
        *,
        long_only: bool = False,
        book_id: str = "R_residual",
        tick_i: int = 0,
    ) -> list[dict[str, Any]]:
        """Apply exits then entries at bar close. `state` holds per-symbol entry_ts/cooldown for this book."""
        fills: list[dict[str, Any]] = []
        if not self.last_z:
            return fills
        # exits
        for s in list(book.positions.keys()):
            qty = float(book.positions.get(s) or 0.0)
            if abs(qty) < 1e-12:
                continue
            st = state.setdefault(s, {})
            held = now_ts - float(st.get("entry_ts") or now_ts)
            z = self.last_z.get(s)
            reason = None
            if held >= self.max_hold_sec:
                reason = "time_stop"
            elif held >= self.min_hold_sec and z is not None:
                if abs(z) <= self.exit_z:
                    reason = "revert"
                elif abs(z) >= self.stop_z and ((qty < 0 and z > 0) or (qty > 0 and z < 0)):
                    reason = "z_stop"
            if not reason:
                continue
            q = self._quote(s, snaps) or (self.last_px.get(s) or 0, self.last_px.get(s) or 0, self.last_px.get(s) or 0, 0)
            mid, bid, ask, _ = q
            if not mid:
                continue
            f = book.close_position(
                symbol=s, mid=mid, bid=bid, ask=ask,
                meta={"i": tick_i, "book": book_id, "exit_reason": reason, "z": round(z, 3) if z is not None else None,
                      "held_sec": round(held, 1)},
            )
            if f:
                fills.append(f)
                state[s] = {"cooldown_until": now_ts + self.cooldown_sec}
        # entries
        open_n = sum(1 for q in book.positions.values() if abs(q) > 1e-12)
        cands = sorted(
            ((abs(z), s, z) for s, z in self.last_z.items() if abs(z) >= self.entry_z),
            reverse=True,
        )
        entered = 0
        for _, s, z in cands:
            if open_n >= self.max_positions or entered >= self.max_entries_per_bar:
                break
            if abs(float(book.positions.get(s) or 0.0)) > 1e-12:
                continue
            st = state.get(s) or {}
            if now_ts < float(st.get("cooldown_until") or 0):
                continue
            side = "sell" if z > 0 else "buy"
            if long_only and side == "sell":
                continue
            q = self._quote(s, snaps)
            if not q:
                continue
            mid, bid, ask, hs = q
            f = book.maybe_trade(
                symbol=s, side=side, mid=mid, bid=bid, ask=ask, notional_usd=self.size_usd,
                meta={"i": tick_i, "book": book_id, "entry": True, "z": round(z, 3),
                      "beta": [round(b, 3) for b in self.last_beta.get(s, (0.0, 0.0))],
                      "half_spread_bps": round(hs, 2)},
            )
            if f:
                fills.append(f)
                state[s] = {"entry_ts": now_ts, "entry_z": z}
                open_n += 1
                entered += 1
        return fills

    def summary(self) -> dict[str, Any]:
        top = sorted(self.last_z.items(), key=lambda kv: abs(kv[1]), reverse=True)[:8]
        return {
            "bars_closed": self.bars_closed,
            "warm": self.bars_closed >= self.min_bars,
            "n_z": len(self.last_z),
            "top_abs_z": [[s, round(z, 2)] for s, z in top],
        }


class RandomMatched:
    """Random-entry baseline with the same turnover as a reference ledger.

    mode="mirror_fill": every time the reference book fills $N, trade $N on a random eligible symbol
    with a random side (same fill count and notional, i.e. same turnover).
    mode="mirror_pos": when the reference opens a name, open a random other name with a random side;
    when the reference closes that name, close the paired random name (same count, size, hold time).
    """

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.pair: dict[str, str] = {}

    def mirror_fill(
        self,
        book: Portfolio,
        ref_fill: dict[str, Any],
        snaps: dict[str, dict[str, Any]],
        pool: list[str],
        *,
        max_open: int,
        sym_cap: float,
        book_id: str,
        tick_i: int,
    ) -> dict[str, Any] | None:
        notional = float(ref_fill.get("notional_usd") or 0)
        if notional < 1:
            return None
        opts = [s for s in pool if (snaps.get(s) or {}).get("mid") and not (snaps.get(s) or {}).get("error")]
        self.rng.shuffle(opts)
        side = self.rng.choice(["buy", "sell"])
        for s in opts[:25]:
            snap = snaps[s]
            held = abs(float(book.positions.get(s) or 0.0)) > 1e-12
            n_open = sum(1 for q in book.positions.values() if abs(q) > 1e-12)
            if not held and n_open >= max_open:
                continue
            if abs(float(book.positions.get(s) or 0.0)) * float(snap["mid"]) + notional > sym_cap + 1e-6:
                continue
            return book.maybe_trade(
                symbol=s, side=side, mid=float(snap["mid"]), bid=float(snap.get("bid") or snap["mid"]),
                ask=float(snap.get("ask") or snap["mid"]), notional_usd=notional,
                meta={"i": tick_i, "book": book_id, "random": True, "ref_symbol": ref_fill.get("symbol")},
            )
        return None

    def mirror_pos(
        self,
        book: Portfolio,
        ref_fill: dict[str, Any],
        quote_fn,
        pool: list[str],
        *,
        book_id: str,
        tick_i: int,
    ) -> dict[str, Any] | None:
        ref_sym = str(ref_fill.get("symbol"))
        if ref_fill.get("exit") or ref_fill.get("exit_reason"):
            mine = self.pair.pop(ref_sym, None)
            if not mine:
                return None
            q = quote_fn(mine)
            if not q:
                return None
            mid, bid, ask = q[0], q[1], q[2]
            return book.close_position(symbol=mine, mid=mid, bid=bid, ask=ask,
                                       meta={"i": tick_i, "book": book_id, "random": True, "ref_symbol": ref_sym})
        held = {s for s, q in book.positions.items() if abs(q) > 1e-12}
        opts = [s for s in pool if s not in held and quote_fn(s)]
        if not opts:
            return None
        mine = self.rng.choice(opts)
        side = self.rng.choice(["buy", "sell"])
        mid, bid, ask = quote_fn(mine)[:3]
        f = book.maybe_trade(symbol=mine, side=side, mid=mid, bid=bid, ask=ask,
                             notional_usd=float(ref_fill.get("notional_usd") or 0),
                             meta={"i": tick_i, "book": book_id, "random": True, "ref_symbol": ref_sym})
        if f:
            self.pair[ref_sym] = mine
        return f
