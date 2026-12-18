# -*- coding: utf-8 -*-
"""Minga 解析器 v2: 修复核验发现的 TP 系统性缺陷。
- 多档 TP 列表 (逗号/&/and 分隔) 全量提取
- TPn 序号引用污染过滤 (数值合理性: >5 且在同侧)
- targeting x / 区间 a-b (取首值保守) / Re-Entry Limits 多信号分段
- k 后缀、SL at、黑名单 ticker 沿用"""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent

def ms(ts):
    return int(datetime.fromisoformat(ts).astimezone(timezone.utc).timestamp() * 1000)

def px(v):
    v = str(v).replace(",", "").strip()
    if v.lower().endswith("k"):
        return float(v[:-1]) * 1000
    if v.lower().endswith("m"):
        return float(v[:-1]) * 1000000
    return float(v)

def clean(t):
    t = t.replace("\n", " ")
    t = re.sub(r">.*?\[([^\]]*)\]\([^)]*\)", r" \1 ", t)
    t = re.sub(r"<@&?\d+>", " ", t)
    return t

def extract_tps(t, sl):
    vals = []
    vals += re.findall(r"TP\s*\d?\s*[:：]\s*(\d+(?:\.\d+)?k?)", t, re.I)
    for m in re.finditer(
            r"(?:Targets?|Take\s+Profit(?:\s+Levels)?|Full\s+TP)[s]?\s*[:：]?\s*"
            r"((?:\d+(?:\.\d+)?k?(?:\s*(?:,|&|and|-|–|to)\s*)?){1,6})", t, re.I):
        vals += re.findall(r"(\d+(?:\.\d+)?k?)", m.group(1))
    vals += re.findall(r"[Tt]argeting\s+(\d+(?:\.\d+)?k?)", t)
    out = []
    for x in vals:
        try:
            v = px(x)
        except ValueError:
            continue
        if v < 5 or v in out:
            continue
        if sl and abs(v - sl) / max(sl, 1e-9) > 0.5:
            continue   # 距 SL 50% 以外的"TP"视为序号污染/无关数字
        out.append(v)
    return out

def parse_one(seg, t_ms, n, sym, side):
    """单段信号解析: 返回 signal dict 或 None。"""
    entry = None
    me = re.search(r"\*\*?Entry:?\*\*?\s*(Market|[\d,.]+k?)", seg, re.I) or \
        re.search(r"Entry:\s*(Market|[\d,.]+k?)", seg, re.I)
    if me and me.group(1).upper() != "MARKET":
        try:
            entry = px(me.group(1))
        except ValueError:
            pass
    msl = re.search(r"(?:Stop\s*Loss|StopLoss|SL)(?:\s+at)?\s*:?\*?\*?\s*(\d+(?:\.\d+)?k?)", seg, re.I)
    if not msl:
        return None
    sl = px(msl.group(1))
    tps = extract_tps(seg, sl)
    is_long = side == "LONG"
    ok = all((tp > sl) if is_long else (tp < sl) for tp in tps)
    if entry is not None:
        ok = ok and all((sl < entry < tp) if is_long else (tp < entry < sl) for tp in tps)
    if tps and not ok:
        return None
    order_type = "LIMIT" if entry is not None else "MARKET"
    exsym = sym if sym.endswith("USDT") else sym + "USDT"
    return {"kind": "signal", "symbol": exsym, "exchange_symbol": exsym,
            "side": "LONG" if is_long else "SHORT",
            "order_type": order_type,
            "entry_price": entry, "entry_prices": [entry] if entry else [],
            "sl": sl, "tp_levels": tps,
            "ts_ms": t_ms, "id": f"M{n}", "text": seg[:70], "sl_src": "explicit"}

def main():
    rows = [json.loads(l) for l in (HERE / "bt_newchan3/msgs.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    rows.sort(key=lambda r: r["ts"])
    AUTHORS = {"Mιɳɠα", "Mιɳɠα ₿↑", "Minga"}
    xs = [r for r in rows if r["author"] in AUTHORS]
    sigs, manages = [], []
    last_open = None
    n = 0
    for r in xs:
        t = clean(r["content"] or "")
        t_ms = ms(r["ts"])
        heads = list(re.finditer(
            r"(?:Trade No\.\s*\d+\s*(?:\*\*)?\s*|#\d+\s+(?:Market\s+)?(?!(?:MARKET|HEDGE|SCALP|SWING)\b))"
            r"([A-Z]{2,6})\s+(?:(?:Scalp|Hedge|Re-?Entry)\s+)?(Long|Short)",
            t, re.I))
        heads += [m for m in re.finditer(
            r"(?:#\d+\s+)?(?:Market\s+|Hedge\s+|Scalp\s+)?(Shorted|Longed)\s+(?!(?:WITH|HERE|THE|AND|IT|AT|ALL|FROM)\b)([A-Z]{2,6})", t, re.I)]
        heads += [m for m in re.finditer(
            r"(?<![#\w])([A-Z]{2,6})\s+(?:Scalp\s+|Hedge\s+)?(Long|Short)\s*(?:[|｜]|Risk)",
            t, re.I)]
        heads.sort(key=lambda m: m.start())
        if heads:
            parsed_any = False
            for hi, m in enumerate(heads):
                g = m.groups()
                if g[0].lower().rstrip("ed") in ("short", "long") and g[0].lower().endswith("ed"):
                    side = g[0].upper().rstrip("ED")
                    side = "SHORT" if g[0].lower().startswith("short") else "LONG"
                    sym = g[1].upper()
                else:
                    sym, side = g[0].upper(), g[1].upper()
                seg_end = heads[hi + 1].start() if hi + 1 < len(heads) else len(t)
                seg = t[m.start():seg_end]
                sig = parse_one(seg, t_ms, n, sym, side)
                if sig:
                    sigs.append(sig)
                    last_open = sig["exchange_symbol"]
                    n += 1
                    parsed_any = True
            if parsed_any:
                continue
        # ---- 管理 ----
        low = t.lower()
        act = None
        # 噪音排除: 分析/营销/译文/观察类
        if re.search(r"(译文|youtube|challenge|apex|game.plan|observ\w+|eyeing|looking (?:for|at)|radar|keep.{0,10}radar|market update|on track|waiting for the lower|front.?ran)", low):
            act = None
        else:
            msl = re.search(r"mov(?:ing|e)\s+(?:the\s+)?sl\s+to\s+([\d.,]+)\s*k?", low)
            mbe = re.search(
                r"(?:sl|stop\s?loss)\s*(?:to|at|is\s*(?:now)?\s*at|\()\s*"
                r"(?:be|breakeven)?\s*[\(（]?\s*([\d.,]+k?)", low)
            pushed_be = re.search(
                r"(push\w*|put\w*|mov\w*|placing|set\w*)\w*\s+(?:my\s+|the\s+)?(?:sl|stop\s?loss)"
                r"[^.,;]{0,30}?\b(be|breakeven)\b", low)
            if msl:
                v = msl.group(1).replace(",", "")
                v = px(v) if re.search(r"\d+\.\d+k\b", msl.group(0)) else float(v)
                act = {"action_type": "MOVE_BE", "stop_price": v}
            elif mbe and (pushed_be or "at be" in low or "(be" in low or "be (" in low or "to be" in low):
                try:
                    v = px(mbe.group(1))
                except ValueError:
                    act = {"action_type": "MOVE_BE"}
                else:
                    act = {"action_type": "MOVE_BE", "stop_price": v}
            elif pushed_be:
                act = {"action_type": "MOVE_BE"}
            elif re.search(r"(stopped out|stop out|hit\s+(?:the\s+)?sl|sl hit|stopped\s+(?:at|on)\s+be)", low):
                act = {"action_type": "CLOSE_ALL"}
            elif re.search(r"(tp\d?\s+(?:was\s+)?hit|hit\s+tp\d?|took\s+(?:the\s+)?tp|tp\d?\s+secured|closed\s+(?:the\s+)?(?:trade|position|rest|it)|closing\s+(?:\w+\s+)?here|full\s+close|fully\s+clos|close\s+(?:the\s+)?#\w+|closed?\s+(?:\d+%|it)\s+?(?:here|at)?|close\w*\s+(?:in\s+a\s+tiny\s+loss|around\s+be))", low):
                act = {"action_type": "CLOSE_ALL"}
            elif re.search(r"(tp.?ed|secured?|trimmed|took\s+(?:another\s+)?(?:\d+%|some\s+(?:more\s+)?profits?))", low):
                pct = re.search(r"(\d{1,2})\s*%", low)
                act = {"action_type": "PARTIAL_TP", "percent": int(pct.group(1)) if pct else 50}
        if act:
            mh = re.search(r"\b(BTC|ETH|SOL|XRP|DOGE|CL|TSLA|META|GOOGL)\b", t, re.I)
            hint = mh.group(1).upper() + "USDT" if mh else last_open
            if hint == "CLUSDTUSDT":
                hint = "CLUSDT"
            manages.append({"kind": "manage", "symbol_hint": hint, "ts_ms": t_ms,
                            "items": [{"params": act, "symbol": hint}]})
            if act["action_type"] == "CLOSE_ALL" and hint == last_open:
                last_open = None
    (HERE / "signals_final.json").write_text(json.dumps(sigs, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "manages.json").write_text(json.dumps(manages, ensure_ascii=False, indent=1), encoding="utf-8")
    by_sym = {}
    for s in sigs:
        by_sym.setdefault(s["exchange_symbol"], []).append(s["ts_ms"])
    wins = [{"symbol": k, "t0": min(v) - 86_400_000, "t1": max(v) + 86_400_000}
            for k, v in by_sym.items()]
    (HERE / "kline_windows.json").write_text(json.dumps(wins), encoding="utf-8")
    multi = sum(1 for r in xs if len(list(re.finditer(r"#\d+\s+[A-Z]", clean(r["content"] or ""), re.I))) >= 2)
    print(f"signals {len(sigs)} | manages {len(manages)} | symbols {list(by_sym)} | multi-head msgs {multi}")

if __name__ == "__main__":
    main()
