# -*- coding: utf-8 -*-
"""SNIPER-FX-PREMIUM 解析器: XAUUSD/GOLD Sell Now @ x Tp@ y Tp2 z SL @ w + emoji 变体。
管理: pips 口径 (close half → PARTIAL_TP 50; closed/done/hit tp → CLOSE_ALL; sl xxx → MOVE_BE+stop_price)。
输出 signals_final.json / manages.json / kline_windows.json。"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent

FXMAP = {
    "XAUUSD": ("XAUTUSDT", "bybit"), "GOLD": ("XAUTUSDT", "bybit"), "XAU": ("XAUTUSDT", "bybit"),
    "EURUSD": ("EURUSDT", "okx"), "GBPUSD": ("GBPUSDT", "okx"),
    "AUDUSD": ("AUDUSDT", "okx"), "NZDUSD": ("NZDUSDT", "okx"),
    "EURGBP": ("EURGBP", "okx"), "GBPNZD": ("GBPNZD", "okx"),
    "GBPJPY": ("GBPJPY", "okx"), "EURJPY": ("EURJPY", "okx"), "AUDJPY": ("AUDJPY", "okx"),
    "BTCUSD": ("BTCUSDT", "bybit"), "BTC": ("BTCUSDT", "bybit"), "ETHUSD": ("ETHUSDT", "bybit"),
}

def ms(ts):
    return int(datetime.fromisoformat(ts).astimezone(timezone.utc).timestamp() * 1000)

def _tps(t, tp1, tp2, is_long):
    """TP 档位合并: 主正则档 + 全文 Tp@/Tp2@ findall 补档 (去重, 同向过滤)。"""
    vals = [tp1] + ([float(tp2)] if tp2 else [])
    for x in re.findall(r"[Tt][Pp]\s*\d?\s*[@：:]?\s*(\d+(?:\.\d+)?)", t):
        try:
            v = float(x)
        except ValueError:
            continue
        if v in vals:
            continue
        s0 = sl_of(t)
        if s0 and ((v > s0) != is_long):
            continue   # 同向过滤: TP 必须在 SL 的盈利侧
        vals.append(v)
    out = []
    for v in vals:
        if v > 5 and v not in out:
            out.append(v)
    return out

def sl_of(t):
    m = re.search(r"SL\s*@?\s*[:：]?\s*(\d+(?:\.\d+)?)", t, re.I)
    return float(m.group(1)) if m else 0.0

def main():
    rows = [json.loads(l) for l in (HERE / "bt_newchan2/msgs.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    rows.sort(key=lambda r: r["ts"])
    sigs, manages = [], []
    last_sym = None
    last_open = None      # 最近未平仓信号 (供无 hint 管理兜底)
    n = 0
    for r in rows:
        t = (r["content"] or "").replace("\n", " ")
        t = re.sub(r">\s*回复.*$", " ", t)
        if t.startswith("回复") or "回复" in t[:12]:
            # relay 翻译/补充消息: 抽管理指令
            t2 = re.sub(r"^.*\]\([^)]*\)", " ", t).strip()
            t = t2 if t2 else ""
            if not t:
                continue
        t_ms = ms(r["ts"])
        # ---- 管理 ----
        low = t.lower()
        if re.search(r"(close|closed|done|hit tp|tp hit|secure|running|pip)", low) and not re.search(r"(buy|sell)\s*(now|limit)?\s*@?\s*[\d.]", low):
            act = None
            if re.search(r"close half|half lot", low):
                act = {"action_type": "PARTIAL_TP", "percent": 50}
            elif re.search(r"(closed|trade is closed|done)", low):
                act = {"action_type": "CLOSE_ALL"}
            elif re.search(r"sell \w+ sl (\d+(?:\.\d+)?)|sl\s+(\d+(?:\.\d+)?)", low) and re.search(r"sl\s*@?\s*[\d.]+", low) and len(t) < 60:
                m = re.search(r"sl\s*@?\s*(\d+(?:\.\d+)?)", low)
                act = {"action_type": "MOVE_BE", "stop_price": m.group(1)}
            if act:
                hint = _sym(t)
                hint = hint or last_open
                manages.append({"kind": "manage", "symbol_hint": hint, "ts_ms": t_ms,
                                "items": [{"params": act, "symbol": hint}]})
                n += 1
                if act["action_type"] == "CLOSE_ALL" and hint == last_open:
                    last_open = None
                continue
            continue
        # ---- 信号 ----
        sym = _sym(t)
        if not sym:
            continue
        em = re.search(
            r"(BUY|SELL)\s*(NOW|LIMIT|MARKET)?\s*@\s*(\d+(?:\.\d+)?)"
            r".{0,80}?(?:TP|Tl|Tp)\s*\d?\s*[@：:]?\s*(\d+(?:\.\d+)?)"
            r"(?:.{0,40}?(?:TP|Tp)\s*2\s*@?\s*[:：]?\s*(\d+(?:\.\d+)?))?"
            r".{0,80}?SL\s*@?\s*[:：]?\s*(\d+(?:\.\d+)?)", t, re.I)
        if not em:
            em = re.search(
                r"(BUY|SELL)\s*(NOW|LIMIT|MARKET)?\s*@\s*(\d+(?:\.\d+)?)"
                r".{0,80}?SL\s*@?\s*[:：]?\s*(\d+(?:\.\d+)?)"
                r".{0,80}?(?:TP|Tl|Tp)\s*\d?\s*[@：:]?\s*(\d+(?:\.\d+)?)"
                r"(?:.{0,40}?(?:TP|Tp)\s*2\s*@?\s*[:：]?\s*(\d+(?:\.\d+)?))?", t, re.I)
            if not em:
                continue
            g = em.groups()
            side, optype, entry, sl, tp1, tp2 = g
        else:
            g = em.groups()
            side, optype, entry, tp1, tp2, sl = g
        sl = float(sl)
        tp1 = float(tp1)
        entry = float(entry) if entry else None
        entry = None if (g[1] or "").upper() in ("NOW", "MARKET") else entry
        if entry is None:
            order_type = "MARKET"
            # 市价单需要参考价定方向: 用 TP/SL 几何
            is_long = tp1 > sl
            ep_ref = None
        else:
            order_type = "LIMIT"
            is_long = tp1 > entry if entry else tp1 > sl
            ep_ref = entry
            if entry is not None and ((is_long and not (sl < entry < tp1)) or (not is_long and not (tp1 < entry < sl))):
                continue
        sym2, venue = FXMAP.get(sym, (sym, "bybit"))
        sigs.append({"kind": "signal", "symbol": sym, "exchange_symbol": sym2,
                     "venue": venue, "side": "LONG" if is_long else "SHORT",
                     "order_type": order_type,
                     "entry_price": entry, "entry_prices": [entry] if entry else [],
                     "ep_ref": ep_ref or (sl * (1.01 if is_long else 0.99)),
                     "sl": sl, "tp_levels": _tps(t, tp1, tp2, is_long),
                     "ts_ms": t_ms, "id": f"S{n}", "text": t[:70], "sl_src": "explicit"})
        last_sym = sym
        last_open = sym
        n += 1
    (HERE / "signals_final.json").write_text(json.dumps(sigs, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "manages.json").write_text(pretty(manages), encoding="utf-8")
    by_sym = {}
    for s in sigs:
        by_sym.setdefault((s["exchange_symbol"], s["venue"]), []).append(s["ts_ms"])
    wins = [{"symbol": k[0], "venue": k[1], "t0": min(v) - 86_400_000, "t1": max(v) + 86_400_000}
            for k, v in by_sym.items()]
    (HERE / "kline_windows.json").write_text(json.dumps(wins), encoding="utf-8")
    ns = sum(1 for s in sigs if s.get("kind") == "signal")
    print(f"signals {ns} | manages {len(manages)} | symbols {len(by_sym)}")

def _sym(t):
    m = re.search(r"\b(XAUUSD|XAU|GOLD|EURUSD|GBPUSD|AUDUSD|NZDUSD|EURGBP|GBPNZD|GBPJPY|EURJPY|AUDJPY|BTCUSD|BTC|ETHUSD)\b", t, re.I)
    return m.group(1).upper() if m else None

def pretty(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
