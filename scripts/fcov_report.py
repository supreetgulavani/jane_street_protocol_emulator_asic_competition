#!/usr/bin/env python3
"""Merge functional coverage files written by the suite (REFLEX_FCOV) and
print bins hit per group, then every bin no test hit.

    python3 scripts/fcov_report.py build/fcov*.json
"""
import collections
import json
import sys

uni = {}
hits = collections.defaultdict(collections.Counter)
for path in sys.argv[1:]:
    d = json.load(open(path))
    for g, bins in d["universe"].items():
        uni.setdefault(g, bins)
    for g, c in d["hits"].items():
        hits[g].update(c)

tot_h = tot_n = 0
missed = []
print(f"{'group':26} {'hit':>4} / {'bins':<4}")
for g, bins in uni.items():
    n_hit = sum(1 for b in bins if hits[g][b])
    tot_h += n_hit
    tot_n += len(bins)
    print(f"{g:26} {n_hit:4} / {len(bins):<4} {100 * n_hit / len(bins):5.1f}%")
    missed += [f"{g}: {b}" for b in bins if not hits[g][b]]
print(f"{'all':26} {tot_h:4} / {tot_n:<4} {100 * tot_h / tot_n:5.1f}%")
print("\nnever hit")
for m in missed:
    print("  " + m)
