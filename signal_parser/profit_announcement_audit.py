# -*- coding: utf-8 -*-
"""Profit-announcement audit: reverse orphan check for missed signals.

Core idea: every profit announcement ("up 5R", "TP hit", "Secured 15%",
"Flying 9R") a trader posts MUST correspond to an entry signal that is
already captured by the parser. Announcements with no in-scope signal in
the preceding window are orphans -- each one is either a missed entry
(new parser variant to support) or noise (analysis/recap).

This closed the "no-#N inverted" gap ("Scalp Longed ETH SL 2654") and the
"direct-format" gap ("BTC Short | Risk 0.5%") in live testing.

Usage:
    python profit_announcement_audit.py <msgs.jsonl> <signals.json> \
        [authors_csv] [window_days]
"""
import bisect
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

PROFIT = re.compile(
    r"(up\s+\d+(?:\.\d+)?\s*R|TP\s?\d?\s*(?:was\s+)?hit|hit\s+TP\d?|"
    r"Flying\s+\d+(?:\.\d+)?\s*R|[Ss]ecured|\+\d+(?:\.\d+)?%)")
LOSS = re.compile(r"(Stopped|stopped out|SL\s+hit|-\dR)")


def to_ms(ts):
    return int(datetime.datetime.fromisoformat(ts)
               .astimezone(timezone.utc).timestamp() * 1000)


def main():
    if len(sys.argv) < 3:
        print("usage: audit <msgs.jsonl> <signals.json> [authors] [days]")
        return
    rows = [json.loads(l) for l in
            Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
            if l.strip()]
    sigs = json.load(open(sys.argv[2], encoding="utf-8"))
    authors = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else None
    win = int(sys.argv[4]) * 86_400_000 if len(sys.argv) > 4 else 10 * 86_400_000
    sig_ts = sorted(s["ts_ms"] for s in sigs
                    if s.get("kind") == "signal")
    orphans = []
    for r in rows:
        if authors and r.get("author") not in authors:
            continue
        t = (r.get("content") or "").replace("\n", " ")
        if not PROFIT.search(t) or LOSS.search(t):
            continue
        ts = to_ms(r["ts"])
        i = bisect.bisect_right(sig_ts, ts)
        if i > 0 and ts - sig_ts[i - 1] < win:
            continue
        ref = re.search(r"\[([^\]]{10,60})\]", t)
        orphans.append({"ts": r["ts"], "ref": ref.group(1) if ref else None,
                        "text": t[:120]})
    print(f"profit announcements audited, orphans: {len(orphans)}")
    for o in orphans:
        print(o["ts"][:16], "| ref:", (o["ref"] or "")[:40],
              "|", o["text"][:90])


if __name__ == "__main__":
    main()
