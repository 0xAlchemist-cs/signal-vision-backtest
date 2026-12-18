# -*- coding: utf-8 -*-
"""Verification scaffolding: 20% random spot-check + three-bucket stats.

Two checks that caught every parser defect in live testing:
  1. spot-check: sample N signals, verify each parsed field against the
     original message text (catches TP-list truncation, k-suffix bugs,
     variant gaps -- 9 defects in the first Minga round);
  2. three-bucket stats: wins / breakeven / losses with breakeven counted
     into win-rate (answers "is the win rate really this low?" without
     re-running anything).

Usage:
    python verification.py sample <signals.json> <msgs.jsonl> [out.json]
    python verification.py stats <trades.json> [be_threshold]
"""
import json
import random
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def sample(signals_path, msgs_path, out_name="verify_sample.json"):
    sigs = json.load(open(signals_path, encoding="utf-8"))
    rows = [json.loads(l) for l in
            Path(msgs_path).read_text(encoding="utf-8").splitlines()
            if l.strip()]
    random.seed(2026)   # fixed seed -> reproducible audits
    sample = random.sample(sigs, max(1, len(sigs) // 5))
    out = []
    for s in sample:
        cand = []
        for r in rows:
            try:
                ts = int(datetime.datetime.fromisoformat(r["ts"])
                         .astimezone(timezone.utc).timestamp() * 1000)
            except Exception:
                continue
            if abs(ts - s["ts_ms"]) < 120_000:
                cand.append(r)
        orig = max(cand, key=lambda r: len(r.get("content") or ""),
                   default=None)
        out.append({"ts": s["ts_ms"], "symbol": s.get("symbol"),
                    "side": s.get("side"), "order_type": s.get("order_type"),
                    "entry": s.get("entry_price"), "sl": s.get("sl"),
                    "tps": s.get("tp_levels"),
                    "orig_ts": orig["ts"] if orig else None,
                    "orig_content": (orig.get("content") or "")[:500]
                    if orig else None})
    Path(out_name).write_text(json.dumps(out, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    print(f"sampled {len(out)}/{len(sigs)} -> {out_name}")


def stats(trades_path, be_thr=0.05):
    tr = json.load(open(trades_path, encoding="utf-8"))
    eff = [t for t in tr if t.get("r") is not None]
    n = len(eff)
    if not n:
        print("no closed trades")
        return
    wins = [t for t in eff if t["r"] > be_thr]
    be = [t for t in eff if -be_thr <= t["r"] <= be_thr]
    loss = [t for t in eff if t["r"] < -be_thr]
    R = sum(t["r"] for t in eff)
    seq = sorted(eff, key=lambda t: t.get("signal_ts_ms") or 0)
    cum = peak = dd = 0.0
    for t in seq:
        cum += t["r"]
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    print(f"eff {n} | W {len(wins)} BE {len(be)} L {len(loss)} | "
          f"sumR {R:+.2f} maxDD {dd:+.2f}")
    print(f"strict win-rate {len(wins)/n*100:.1f}% | "
          f"BE-counted {(len(wins)+len(be))/n*100:.1f}% | "
          f"loss-share {len(loss)/n*100:.1f}%")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "sample":
        sample(sys.argv[2], sys.argv[3],
               sys.argv[4] if len(sys.argv) > 4 else "verify_sample.json")
    elif len(sys.argv) > 1 and sys.argv[1] == "stats":
        stats(sys.argv[2],
              float(sys.argv[3]) if len(sys.argv) > 3 else 0.05)
    else:
        print("usage: verification.py sample|stats ...")
