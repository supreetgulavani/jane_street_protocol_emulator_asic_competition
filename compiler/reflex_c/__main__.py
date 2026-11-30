"""############################################################
# Filename: __main__.py
# Description:  cmd line: python -m reflex_c build prog.rfx [-o outdir]
#
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

import argparse
import sys
from pathlib import Path

from .compiler import CompileError, compile_file


def main(argv=None):
    ap = argparse.ArgumentParser(prog="reflex_c", description="REFLEX rule compiler")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="compile .rfx programs")
    b.add_argument("sources", nargs="+")
    b.add_argument("-o", "--outdir", default="build")
    b.add_argument("-q", "--quiet", action="store_true")
    c = sub.add_parser("check", help="check only, no output files")
    c.add_argument("sources", nargs="+")
    args = ap.parse_args(argv)

    rc = 0
    for src in args.sources:
        try:
            img = compile_file(src)
        except CompileError as e:
            print(e, file=sys.stderr)
            rc = 1
            continue
        for w in img.warnings:
            print(w, file=sys.stderr)
        if args.cmd == "build":
            img.write_all(args.outdir)
            if not args.quiet:
                print(f"{src}: {len(img.states)} states, {len(img.consts)} constants "
                      f"-> {Path(args.outdir) / Path(src).stem}.{{hex,bin,pdl,lst,json}}")
        else:
            print(f"{src}: OK")
    return rc


if __name__ == "__main__":
    sys.exit(main())
