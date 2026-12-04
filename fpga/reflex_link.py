"""Talk to REFLEX on the Nexys A7 over the board's USB-UART.

fpga/uart_host_bridge.sv turns every byte into one step on the host port
(TCK, TMS, TDI; TDO comes back for steps that ask for it). The frames are the
ones test/bench.py drives in simulation: 40 bits for a CSR write, 8 out and 32
in for a read, with TMS low for the whole frame.

    python fpga/reflex_link.py --port COM5 id
    python fpga/reflex_link.py --port COM5 load programs/uart_bitflip.rfx
    python fpga/reflex_link.py --port COM5 go
    python fpga/reflex_link.py --port COM5 read 1          # STATUS
    python fpga/reflex_link.py --port COM5 write 7 0x141   # TX FIFO, tagged last

Needs pyserial. On Windows the board shows up as a COM port; from WSL,
attach it first (usbipd-win) and use /dev/ttyUSB1 (the FT2232's second port).
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compiler"))

BAUD = 3_000_000

# one bridge step: bit 0 TDI, bit 1 TMS, bit 2 sample TDO, bit 3 pulse TCK
def step(tdi=0, tms=0, sample=False, pulse=True):
    return (tdi & 1) | ((tms & 1) << 1) | (4 if sample else 0) | (8 if pulse else 0)


def frame_bytes(bits_out, n_in=0):
    """The step bytes for one host-port frame (as Bench._frame drives it)."""
    out = [step(tms=0, pulse=False)]                         # TCK low, TMS low
    out += [step(tdi=b) for b in bits_out]
    out += [step(sample=True) for _ in range(n_in)]
    out += [step(tms=0, pulse=False), step(tms=1, pulse=False)]   # end of frame
    return bytes(out)


def write_bits(addr, data):
    word = (1 << 39) | ((addr & 0x7F) << 32) | (data & 0xFFFFFFFF)
    return [(word >> i) & 1 for i in range(39, -1, -1)]


def read_bits(addr):
    return [((addr & 0x7F) >> i) & 1 for i in range(7, -1, -1)]


def decode(reply):
    """32 reply bytes (0x30 | TDO, first bit first) -> the register value."""
    v = 0
    for r in reply:
        v = (v << 1) | (r & 1)
    return v


class Link:
    def __init__(self, port, baud=BAUD, timeout=1.0):
        import serial                                       # pyserial
        self.ser = serial.Serial(port, baud, timeout=timeout)
        self.ser.reset_input_buffer()

    def csr_write(self, addr, data):
        self.ser.write(frame_bytes(write_bits(addr, data)))

    def csr_read(self, addr):
        self.ser.write(frame_bytes(read_bits(addr), 32))
        r = self.ser.read(32)
        if len(r) != 32:
            raise IOError(f"no reply from the board ({len(r)} of 32 bytes); "
                          "check the port and that the bitstream is loaded")
        return decode(r)

    def load(self, image, run=True):
        buf = b"".join(frame_bytes(write_bits(a, d)) for a, d in image.csr_writes(run=run))
        self.ser.write(buf)
        self.ser.flush()


def main():
    from reflex_c import compile_file, isa as I
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, default=BAUD)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("id")
    sub.add_parser("go")
    sub.add_parser("status")
    sub.add_parser("load").add_argument("file")
    sub.add_parser("read").add_argument("addr", type=lambda s: int(s, 0))
    p = sub.add_parser("write")
    p.add_argument("addr", type=lambda s: int(s, 0))
    p.add_argument("data", type=lambda s: int(s, 0))
    a = ap.parse_args()
    link = Link(a.port, a.baud)
    if a.cmd == "id":
        v = link.csr_read(I.CSR_ID)
        print(f"ID {v:#010x}" + ("  (REFLEX)" if v == I.ID_VALUE else "  NOT REFLEX"))
    elif a.cmd == "go":
        link.csr_write(I.CSR_CTRL, I.CTRL_RUN | I.CTRL_GO)
    elif a.cmd == "status":
        v = link.csr_read(I.CSR_STATUS)
        print(f"STATUS {v:#010x}: state {v & 63}, phase {(v >> 6) & 3}, run {(v >> 8) & 1}, "
              f"evt {(v >> 13) & 1}, err {(v >> 14) & 1}")
    elif a.cmd == "load":
        img = compile_file(a.file)
        for w in img.warnings:
            print(w)
        link.load(img)
        print(f"loaded {a.file}: {len(img.states)} states")
    elif a.cmd == "read":
        print(f"{link.csr_read(a.addr):#010x}")
    elif a.cmd == "write":
        link.csr_write(a.addr, a.data)


if __name__ == "__main__":
    main()
