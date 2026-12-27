#!/usr/bin/env python3
"""Code coverage of the RTL (src/ only) from a Verilator coverage.dat.

    python3 scripts/coverage_summary.py build/coverage.dat

Prints line, branch, expression and toggle coverage over src/ (the
testbench and the SRAM model are left out), then line and branch per file,
then every line in src/ with a line or branch point that never ran.
"""
import collections
import sys
from pathlib import Path

TYPES = ('v_line', 'v_branch', 'v_expr', 'v_toggle')
NAMES = {'v_line': 'line', 'v_branch': 'branch', 'v_expr': 'expression',
         'v_toggle': 'toggle'}

tot = collections.Counter()
hit = collections.Counter()
per_file = collections.defaultdict(collections.Counter)
missed = set()
for raw in open(sys.argv[1], encoding='latin-1'):
    if not raw.startswith("C '"):
        continue
    body, count = raw.rstrip('\n').rsplit("' ", 1)
    fields = dict(p.split('\x02', 1) for p in body[3:].split('\x01') if '\x02' in p)
    path = fields.get('f', '')
    if '/src/' not in path and not path.startswith('src/'):
        continue
    kind = fields.get('page', '').split('/')[0]
    if kind not in TYPES:
        continue
    n = int(count)
    name = Path(path).name
    tot[kind] += 1
    hit[kind] += n > 0
    per_file[name][kind + '_t'] += 1
    per_file[name][kind + '_h'] += n > 0
    if n == 0 and kind in ('v_line', 'v_branch'):
        missed.add((name, int(fields.get('l', 0))))

print('src/ coverage')
for k in TYPES:
    if tot[k]:
        print(f"  {NAMES[k]:11} {hit[k]:6} / {tot[k]:6}  {100 * hit[k] / tot[k]:5.1f}%")
print('\nper file (line, branch)')
for name in sorted(per_file):
    c = per_file[name]
    cols = []
    for k in ('v_line', 'v_branch'):
        t, h = c[k + '_t'], c[k + '_h']
        cols.append(f"{h:4}/{t:4} {100 * h / t:5.1f}%" if t else ' ' * 15)
    print(f"  {name:34} {cols[0]}   {cols[1]}")
print('\nline or branch points never hit')
for name, line in sorted(missed):
    print(f"  {name}:{line}")
