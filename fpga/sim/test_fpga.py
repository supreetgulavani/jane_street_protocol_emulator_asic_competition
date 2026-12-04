"""The Nexys A7 build in simulation: the PC's side of fpga/reflex_link.py
(its frame_bytes / decode functions, byte for byte) over the board's UART at
3 Mbaud, through fpga/uart_host_bridge.sv, into the unchanged REFLEX design
with the FPGA SRAM (fpga/sram_fpga.v). The MMCM is skipped (SIM)."""

import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "fpga"))
sys.path.insert(0, str(ROOT / "compiler"))

import reflex_link as L                       # noqa: E402
from reflex_c import compile_text, isa as I   # noqa: E402

DIV = 20                                      # 60 MHz / 3 Mbaud


class Pc:
    """The PC end of the USB-UART, timed in clock cycles."""

    def __init__(self, dut):
        self.dut, self.replies = dut, []
        dut.UART_TXD_IN.value = 1
        cocotb.start_soon(self._rx())

    async def send(self, data):
        for byte in data:
            for bit in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
                self.dut.UART_TXD_IN.value = bit
                await ClockCycles(self.dut.CLK100MHZ, DIV)

    async def _rx(self):
        d = self.dut
        while True:
            await RisingEdge(d.CLK100MHZ)
            if int(d.UART_RXD_OUT.value) == 0:
                await ClockCycles(d.CLK100MHZ, DIV + DIV // 2)
                v = 0
                for i in range(8):
                    v |= int(d.UART_RXD_OUT.value) << i
                    await ClockCycles(d.CLK100MHZ, DIV)
                self.replies.append(v)

    async def csr_write(self, addr, data):
        await self.send(L.frame_bytes(L.write_bits(addr, data)))

    async def csr_read(self, addr):
        n = len(self.replies)
        await self.send(L.frame_bytes(L.read_bits(addr), 32))
        for _ in range(2000):
            if len(self.replies) >= n + 32:
                break
            await RisingEdge(self.dut.CLK100MHZ)
        r = self.replies[n:n + 32]
        assert len(r) == 32, f"{len(r)} reply bytes"
        assert all(b & 0xFE == 0x30 for b in r), r
        return L.decode(r)


async def start(dut):
    cocotb.start_soon(Clock(dut.CLK100MHZ, 16666, unit="ps").start())
    dut.CPU_RESETN.value = 0
    dut.JA.value = 0
    await ClockCycles(dut.CLK100MHZ, 10)
    dut.CPU_RESETN.value = 1
    pc = Pc(dut)
    await ClockCycles(dut.CLK100MHZ, 50)
    return pc


@cocotb.test()
async def id_and_registers_over_uart(dut):
    """ID reads RFLX; a register written over the UART reads back."""
    pc = await start(dut)
    assert await pc.csr_read(I.CSR_ID) == I.ID_VALUE
    await pc.csr_write(I.CSR_MATCH, 0xA5C3)
    assert await pc.csr_read(I.CSR_MATCH) == 0xA5C3


WIRE = """
clock 60MHz
pin a = in[0]
pin y = out[0] idle 0
pass a -> y
state S:
  on host_go: event -> S
"""


@cocotb.test()
async def program_load_and_pass_through_on_the_pmods(dut):
    """A program loaded over the UART (the rule words go into the FPGA SRAM)
    runs: JA[0] passes to JB[0], and host go raises EVT on JB[5]."""
    pc = await start(dut)
    img = compile_text(WIRE)
    for a, d in img.csr_writes():
        await pc.csr_write(a, d)
    assert await pc.csr_read(I.CSR_PASS) == img.pass_cfg
    await pc.csr_write(I.CSR_RULE_ADDR, (1 << 31) | 0)       # read rule 0 back
    await ClockCycles(dut.CLK100MHZ, 20)
    lo = await pc.csr_read(I.CSR_RULE_LO)
    hi = await pc.csr_read(I.CSR_RULE_HI)
    assert (hi << 32 | lo) == img.words[0], "rule word through the FPGA SRAM"
    for v in (1, 0, 1, 0):
        dut.JA.value = v
        await ClockCycles(dut.CLK100MHZ, 5)
        assert int(dut.JB.value) & 1 == v
    await pc.csr_write(I.CSR_CTRL, I.CTRL_RUN | I.CTRL_GO)
    await ClockCycles(dut.CLK100MHZ, 50)
    jb = int(dut.JB.value)                     # every bit defined (pull-ups on JC)
    assert (jb >> 5) & 1 == 1 and (jb >> 6) & 1 == 0, f"EVT on JB[5], no ERROR: {jb:#04x}"
