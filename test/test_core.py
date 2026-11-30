"""Engine-level tests: the claims in docs/architecture.md, measured.

These use small purpose-written rule programs (and a few raw rule words the
compiler would refuse) rather than a protocol.
"""

import random

import cocotb
from cocotb.triggers import RisingEdge

from bench import Bench, bit
from reflex_c import compile_text, isa as I

ECHO = """
clock 50MHz
pin a   = in[0]
pin y   = out[0] idle 0
pin od  = uio[3] open-drain idle z
state S:
  on a rise: drive y 1; drive od 0
  on a fall: drive y 0; release od
"""

HOP = """
clock 50MHz
pin a = in[0]
pin b = in[1]
pin y = out[0] idle 0
state P:
  on a rise: drive y 1 -> Q
state Q:
  on b rise: drive y 0 -> P
"""


async def edge_to_response(b, dut, set_fn, out_fn, new_in, expect):
    """Drive an input and count rising clock edges until the output changes.
    Edge 1 is the first edge at which the chip can see the new input level."""
    set_fn(new_in)
    await RisingEdge(dut.clk)             # value now in tb's falling-edge register...
    n = 0
    primed = out_fn() != expect           # the output must move to 'expect'
    while True:
        await RisingEdge(dut.clk)         # ...and sampled by the chip from here on
        n += 1
        v = out_fn()
        if primed and v == expect:
            return n
        primed |= v != expect
        assert n < 40, "no response"


@cocotb.test()
async def csr_access(dut):
    """Host port: ID, rule memory write/readback, constants, config."""
    b = Bench(dut)
    await b.start()
    assert await b.csr_read(I.CSR_ID) == I.ID_VALUE
    rnd = random.Random(1)
    words = {a: rnd.getrandbits(64) for a in (0, 1, 2, 77, 128, 255)}
    for a, w in words.items():
        await b.csr_write(I.CSR_RULE_ADDR, a)
        await b.csr_write(I.CSR_RULE_LO, w & 0xFFFFFFFF)
        await b.csr_write(I.CSR_RULE_HI, w >> 32)
    assert await b.csr_read(I.CSR_RULE_ADDR) == 0      # 255 + 1 wraps
    for a, w in words.items():
        await b.csr_write(I.CSR_RULE_ADDR, a | (1 << 31))     # read request
        lo = await b.csr_read(I.CSR_RULE_LO)
        hi = await b.csr_read(I.CSR_RULE_HI)
        assert (hi << 32) | lo == w, f"rule {a} readback"
    await b.csr_write(I.CSR_CONST_ADDR, 0)
    for i in range(16):
        await b.csr_write(I.CSR_CONST_DATA, 0x1111 * i)
    for i in (0, 5, 15):
        await b.csr_write(I.CSR_CONST_ADDR, i)
        assert await b.csr_read(I.CSR_CONST_DATA) == 0x1111 * i
    await b.csr_write(I.CSR_CHAN_CFG, 0x9ABC_55AA & 0x9FFF_FFFF)
    assert await b.csr_read(I.CSR_CHAN_CFG) == 0x9ABC_55AA & 0x9FFF_FFFF
    await b.csr_write(I.CSR_MATCH, 0xFEA0)
    assert await b.csr_read(I.CSR_MATCH) == 0xFEA0
    assert b.error == 0


@cocotb.test()
async def fixed_latency_4_cycles(dut):
    """Pin edge to pin response is exactly 4 clock edges, every time, on a
    push-pull output and on an open-drain channel, with the engine armed."""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(ECHO))
    await b.cycles_wait(20)
    rnd = random.Random(7)
    seen = set()
    for i in range(60):
        await b.cycles_wait(rnd.randint(3, 12))
        lvl = (i + 1) & 1
        n = await edge_to_response(b, dut, lambda v: b.set_in(0, v), lambda: b.out(0),
                                   lvl, lvl)
        seen.add(n)
        # open-drain channel moved in the same cycle
        assert bit(dut.uio_oe, 3) == lvl and bit(dut.uio_out, 3) == 0
    assert seen == {4}, f"latency must be exactly 4 cycles, saw {sorted(seen)}"
    dut._log.info("pin edge -> pin response: 4 clock edges in 60 of 60 trials")


@cocotb.test()
async def fetch_window_holds_events(dut):
    """An edge that arrives while the engine fetches the next state's rules is
    held and acted on in the first armed cycle: worst case 4 + 6 cycles."""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(HOP))
    await b.cycles_wait(20)
    lat = {}
    for gap in range(1, 12):
        # a rises -> state Q is being fetched; b rises 'gap' cycles later
        b.set_in(0, 1)
        await b.cycles_wait(gap)
        n = await edge_to_response(b, dut, lambda v: b.set_in(1, v), lambda: b.out(0), 1, 0)
        lat[gap] = n
        b.set_in(0, 0)
        b.set_in(1, 0)
        await b.cycles_wait(20)
    assert max(lat.values()) == 10 and min(lat.values()) == 4, lat
    assert all(lat[g] == 4 for g in range(7, 12)), lat       # past the window: 4 again
    assert b.error == 0, "a held event is not an error"
    dut._log.info(f"second edge 'gap' cycles after the first -> latency: {lat}")


@cocotb.test()
async def lost_event_is_reported(dut):
    """Two edges of the same kind inside one fetch window cannot both be
    served. The second one is not dropped silently: ERROR (overrun) is set."""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(HOP))
    await b.cycles_wait(20)
    b.set_in(0, 1)                 # P -> Q, fetch starts
    await b.cycles_wait(4)
    for v in (1, 0, 1):            # rise, fall, rise on b inside the window
        b.set_in(1, v)
        await b.cycles_wait(1)
    await b.cycles_wait(20)
    assert b.error == 1
    assert (await b.errors()) == I.ERR_OVERRUN


@cocotb.test()
async def priority_lowest_index_wins(dut):
    src = """
clock 50MHz
pin a = in[0]
pin b = in[1]
pin c = in[2]
pin d = in[3]
pin y0 = out[0] idle 0
pin y1 = out[1] idle 0
pin y2 = out[2] idle 0
pin y3 = out[3] idle 0
state S:
  on a rise: toggle y0
  on b rise: toggle y1
  on c rise: toggle y2
  on d rise: toggle y3
"""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(src))
    await b.cycles_wait(20)
    exp = 0
    for mask in range(1, 16):
        b.ui = (b.ui & 0x07) | (mask << 3)       # the chosen inputs rise together
        dut.ui_raw.value = b.ui
        await b.cycles_wait(8)
        winner = (mask & -mask).bit_length() - 1
        exp ^= 1 << winner
        got = (int(dut.uo_out.value) >> 3) & 0xF
        assert got == exp, f"inputs {mask:04b}: outputs {got:04b}, expected {exp:04b}"
        b.ui &= 0x07
        dut.ui_raw.value = b.ui
        await b.cycles_wait(8)


@cocotb.test()
async def open_drain_enforced_in_hardware(dut):
    """Raw rule words that try to drive an open-drain channel high (the
    compiler refuses to produce these). The pad must still never be driven
    high: uio_oe & uio_out stays 0 on that channel for every pin op."""
    b = Bench(dut)
    await b.start()
    rules = []
    ops = [I.P_HIGH, I.P_TOGGLE, I.P_DATA, I.P_NEXT, I.P_SAMPLE, I.P_LOW, I.P_RELEASE]
    for st in range(len(ops)):
        nxt = (st + 1) % len(ops)
        rules += [I.pack(src=I.SRC_PIN0 + 8, evt=I.EVT_RISE, p1_ch=5, p1_op=ops[st],
                         data_op=I.D_LOAD_CONST, const_idx=0, smp_src=I.SMP_ONE,
                         next=nxt, next_alt=nxt), 0, 0, 0]
    await b.csr_write(I.CSR_CTRL, I.CTRL_SRST)
    await b.csr_write(I.CSR_CHAN_CFG, I.cfg_word(od=1 << 5, init_oe=0xFF, init_val=0x1FFF,
                                                 msb_first=1))
    await b.csr_write(I.CSR_CONST_ADDR, 0)
    await b.csr_write(I.CSR_CONST_DATA, 0xFF)
    await b.csr_write(I.CSR_RULE_ADDR, 0)
    for w in rules:
        await b.csr_write(I.CSR_RULE_LO, w & 0xFFFFFFFF)
        await b.csr_write(I.CSR_RULE_HI, w >> 32)
    await b.run()
    bad = 0
    for i in range(40):
        b.set_in(0, i & 1)
        for _ in range(12):
            await RisingEdge(dut.clk)
            bad |= bit(dut.uio_oe, 5) & bit(dut.uio_out, 5)
    assert bad == 0, "an open-drain channel was driven high"


@cocotb.test()
async def fifo_errors_are_never_silent(dut):
    b = Bench(dut)
    await b.start()
    # TX overflow: 9th push into an 8-deep FIFO
    await b.tx_push(*range(8))
    assert b.error == 0 and (await b.status())["tx_full"] == 1
    await b.tx_push(99)
    assert b.error == 1 and (await b.errors()) == I.ERR_TX_OVF
    await b.csr_write(I.CSR_CTRL, I.CTRL_SRST)
    assert b.error == 0 and (await b.status())["tx_empty"] == 1
    # TX underflow and RX overflow from rules
    src = """
clock 50MHz
pin a = in[0]
pin c = in[1]
state S:
  on a rise: load_tx
  on c rise: store_rx
"""
    await b.load(compile_text(src))
    await b.cycles_wait(10)
    b.set_in(0, 1)
    await b.cycles_wait(10)
    assert (await b.errors()) == I.ERR_TX_UNF
    await b.clear_flags()
    for i in range(9):
        b.set_in(1, 1)
        await b.cycles_wait(6)
        b.set_in(1, 0)
        await b.cycles_wait(6)
    assert (await b.errors()) == I.ERR_RX_OVF
    assert len(await b.rx_drain()) == 8
    assert await b.rx_pop() is None         # empty read: valid = 0, no error


@cocotb.test()
async def halt_and_single_step(dut):
    src = """
clock 50MHz
pin y = out[0] idle 0
state A:
  on always: toggle y -> B
state B:
  on always: toggle y; halt -> A
"""
    b = Bench(dut)
    await b.start()
    await b.load(compile_text(src))
    await b.cycles_wait(40)
    st = await b.status()
    assert st["run"] == 0 and st["state"] == 0 and b.out(0) == 0   # ran A, B, halted
    for k in range(1, 5):
        await b.csr_write(I.CSR_CTRL, I.CTRL_STEP)                 # one rule per step
        await b.cycles_wait(20)
        st = await b.status()
        assert st["state"] == k % 2 and b.out(0) == k % 2, (k, st)
        assert st["run"] == 0
