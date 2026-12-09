#!/usr/bin/env python3
"""Write the CSR load images that tb_smoke.v reads, so `make smoke` needs no
Python: echo.csr (echo.rfx) and uart.csr (programs/uart_tx.rfx, 115200 baud).

One line per host write, 10 hex digits: the 40-bit write frame
{1, addr[6:0], data[31:0]}. The first line is the number of writes.

    python3 test/smoke/gen.py          (re-run after changing the compiler
                                        or either program; make compiler
                                        checks the files are up to date)
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "compiler"))
from reflex_c import compile_file  # noqa: E402

IMAGES = {"echo.csr": HERE / "echo.rfx", "uart.csr": ROOT / "programs" / "uart_tx.rfx"}


def image_text(src):
    w = compile_file(src).csr_writes(run=True)
    lines = [f"{len(w):010x}"] + [f"{(1 << 39) | ((a & 0x7F) << 32) | (d & 0xFFFFFFFF):010x}"
                                  for a, d in w]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    for name, src in IMAGES.items():
        (HERE / name).write_text(image_text(src))
        print(f"wrote test/smoke/{name}")
