# -*- coding: utf-8 -*-
"""K-line fallback sources for long-window backtests.

Three tiers, tried in order of preference:
  1. OKX spot (6+ months of 1m depth, spot price anchors real assets,
     e.g. XAUT-USDT for gold, BTC/ETH/SOL spot);
  2. Bybit linear perp (fast, but 1m depth only ~3.5 months);
  3. Yahoo chart API 1h (free, no key, any FX pair via "EURUSD=X",
     coarse-grained fallback -- use hour-last-bar semantics and
     round signal timestamps up to the next hour to avoid look-ahead).

All functions return rows [ts_ms, open, high, low, close] sorted by ts.
HTTP guards: https + host allowlist + private/loopback IP refusal.
"""
import ipaddress
import json
import socket
import time
import urllib.parse
import urllib.request

_OKX = "www.okx.com"
_BYBIT = "api.bybit.com"
_YH = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")


def _guard(url, allow):
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or p.hostname not in allow:
        raise ValueError("illegal url")
    for _, _, _, _, sa in socket.getaddrinfo(p.hostname, 443):
        ip = ipaddress.ip_address(sa[0])
        if ip.version == 4 and (ip.is_private or ip.is_loopback or
                                ip.is_link_local or ip.is_reserved):
            raise ValueError("private ip")


def _get(url, allow, tries=4):
    _guard(url, allow)
    for a in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except Exception:
            if a == tries - 1:
                raise
            time.sleep(2 * (a + 1))


def okx_spot(inst_id, t0, t1):
    """OKX spot 1m history (deep; e.g. 'XAUT-USDT', 'BTC-USDT')."""
    rows, end = [], t1
    while end > t0:
        q = urllib.parse.urlencode({"instId": inst_id, "bar": "1m",
                                    "after": end, "limit": 100})
        d = _get("https://" + _OKX + "/api/v5/market/history-candles?" + q, _OKX)
        data = d.get("data") or []
        if not data:
            break
        rows += [[int(it[0]), float(it[1]), float(it[2]), float(it[3]), float(it[4])]
                 for it in data]
        cur = min(int(it[0]) for it in data)
        if len(data) < 100:
            break
        end = cur - 1
        time.sleep(0.15)
    return _dedupe(rows)


def bybit_linear(symbol, t0, t1):
    """Bybit linear perp 1m (fast; depth ~3.5 months)."""
    rows, end = [], t1 + 60_000
    while end > t0:
        q = urllib.parse.urlencode({"category": "linear", "symbol": symbol,
                                    "interval": "1", "start": t0,
                                    "end": end, "limit": 1000})
        d = _get("https://" + _BYBIT + "/v5/market/kline?" + q, _BYBIT)
        lst = (d.get("result") or {}).get("list") or []
        if not lst:
            break
        rows += [[int(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4])]
                 for b in lst]
        oldest = min(int(b[0]) for b in lst)
        if len(lst) < 1000:
            break
        end = oldest - 1
        time.sleep(0.08)
    return _dedupe(rows)


def yahoo_1h(pair, t0_seconds, rng="250d"):
    """Yahoo chart API 1h candles for FX pairs ("EURUSD=X" etc)."""
    q = urllib.parse.urlencode({"interval": "60m", "range": rng,
                                "includePrePost": "false"})
    rows = []
    for host in _YH:
        url = ("https://" + host + "/v8/finance/chart/" +
               urllib.parse.quote(pair) + "?" + q)
        try:
            d = _get(url, _YH)
            res = (d.get("chart") or {}).get("result") or []
            if not res:
                continue
            ts = res[0].get("timestamp") or []
            quote = (res[0].get("indicators") or {}).get("quote") or [{}]
            o, h, l, c = (quote[0].get(k) or [] for k in
                          ("open", "high", "low", "close"))
            rows = [[a * 1000, b, cc, dd, e]
                    for a, b, cc, dd, e in zip(ts, o, h, l, c)
                    if b and cc and dd and e and a * 1000 >= t0_seconds * 1000]
            break
        except Exception:
            continue
    return _dedupe(rows)


def _dedupe(rows):
    seen, out = set(), []
    for r in sorted(rows, key=lambda x: x[0]):
        if r[0] not in seen:
            seen.add(r[0])
            out.append(r)
    return out
