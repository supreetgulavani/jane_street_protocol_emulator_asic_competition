"""Random regression: random rule words, random pin activity, random host
traffic, all in lockstep with the reference model.

The rule words are random bit patterns (including reserved encodings the
compiler never emits), constrained only so the engine keeps moving: next
states stay inside the programmed range and 'halt' is rare. Any cycle in
which the chip and the model disagree on any output pin fails the test. The
host keeps reading STATUS and TIMESTAMP, so internal state (current state,
shift register, counter, measured interval) is compared too, bit by bit on
TDO.

REFLEX_SEEDS (default 6) and REFLEX_RANDOM_CYCLES (default 12000) scale it.
"""

import os
import random

import cocotb
from cocotb.triggers import RisingEdge

from bench import Bench
from reflex_c import isa as I

N_STATES = 8


def random_program(rnd):
    words = []
    for st in range(N_STATES):
        for r in range(4):
            w = rnd.getrandbits(64)
            f = I.unpack(w)
            f["next"] = rnd.randrange(N_STATES)
            # the link bit is random: a call; make a share of them returns (next = 63).
            # A call saves state + 1, so none from the last state: state N_STATES
            # is unwritten rule memory (X in the RTL, 0 in the model).
            if f["link"] and rnd.random() < 0.4:
                f["next"] = I.RET_STATE
            elif f["link"] and st == N_STATES - 1:
                f["link"] = 0
            f["f_halt"] = 1 if rnd.random() < 0.01 else 0
            # bias triggers towards things that happen
            roll = rnd.random()
            if roll < 0.55:
                f["src"] = I.SRC_PIN0 + rnd.randrange(13)
            elif roll < 0.8:
                f["src"] = rnd.choice([I.SRC_TMRA, I.SRC_TMRB, I.SRC_GO, I.SRC_TXNE,
                                       I.SRC_CNTZ, I.SRC_MATCH, I.SRC_PARITY])
            elif roll < 0.85:
                f["src"] = I.SRC_ALWAYS
            if rnd.random() < 0.5:
                f["qual_en"] = 0
            if rnd.random() < 0.6:
                f["tmr_cond"] = 0
            # The frame buffer is never written here, and an unwritten SRAM byte
            # is undefined in the RTL (X) but 0 in the model; so random programs
            # set the pointer and store, but never load_mem. Lane ops stay random.
            if f["mem_op"] == I.M_LOAD:
                f["mem_op"] = I.M_STORE
            words.append(I.pack(**f))
    consts = [rnd.choice([0, 1, 2, 3, 5, 9, 17, 40, 200, rnd.getrandbits(16)])
              for _ in range(16)]
    cfg = I.cfg_word(rnd.getrandbits(8), rnd.getrandbits(8), rnd.getrandbits(13),
                     rnd.getrandbits(1))
    return words, consts, cfg, rnd.getrandbits(16)


async def pin_noise(b, dut, rnd, stop):
    while not stop:
        for _ in range(rnd.choice([1, 1, 2, 3, 5, 9, 30])):
            await RisingEdge(dut.clk)
        if rnd.random() < 0.5:
            b.ui = (b.ui & 0x07) | ((((b.ui >> 3) ^ (1 << rnd.randrange(5))) & 0x1F) << 3)
            dut.ui_raw.value = b.ui
        else:
            b.ext_low ^= 1 << rnd.randrange(8)
            dut.ext_low.value = b.ext_low


async def one_seed(dut, seed, cycles):
    """Load one random program and run it for `cycles` under random pin noise
    and host traffic. The bench compares the RTL with the model every cycle.
    Returns (rule firings, distinct rules that fired)."""
    rnd = random.Random(seed)
    b = Bench(dut)
    b.record_fired = True
    await b.start()
    words, consts, cfg, match = random_program(rnd)
    await b.csr_write(I.CSR_CTRL, I.CTRL_SRST)
    await b.csr_write(I.CSR_CHAN_CFG, cfg)
    await b.csr_write(I.CSR_MATCH, match)
    await b.csr_write(I.CSR_CONST_ADDR, 0)
    for c in consts:
        await b.csr_write(I.CSR_CONST_DATA, c)
    await b.csr_write(I.CSR_RULE_ADDR, 0)
    for w in words:
        await b.csr_write(I.CSR_RULE_LO, w & 0xFFFFFFFF)
        await b.csr_write(I.CSR_RULE_HI, w >> 32)
    await b.run()
    stop = []
    cocotb.start_soon(pin_noise(b, dut, rnd, stop))
    start = b.cycles
    while b.cycles - start < cycles:
        roll = rnd.random()
        if roll < 0.25:
            await b.csr_read(I.CSR_STATUS)
        elif roll < 0.4:
            await b.csr_read(I.CSR_TIMESTAMP)
        elif roll < 0.6:
            await b.csr_write(I.CSR_TX_FIFO, rnd.getrandbits(8))
        elif roll < 0.75:
            await b.csr_read(I.CSR_RX_FIFO)
        elif roll < 0.85:
            await b.csr_write(I.CSR_CTRL, I.CTRL_RUN | I.CTRL_GO)
        elif roll < 0.9:
            await b.csr_write(I.CSR_ERROR, rnd.getrandbits(9))
        elif roll < 0.95:
            await b.csr_write(I.CSR_CTRL, I.CTRL_RUN)          # resume after a halt
        elif roll < 0.97:
            await b.csr_write(I.CSR_CTRL, I.CTRL_STEP)
        else:
            await b.csr_write(I.CSR_CTRL, I.CTRL_RUN | I.CTRL_INIT)
        await b.cycles_wait(rnd.randrange(1, 60))
    stop.append(1)
    await b.cycles_wait(40)
    return len(b.fired), len({(s, r) for _, s, r in b.fired})


@cocotb.test()
async def random_programs_lockstep(dut):
    """Random programs in lockstep with the reference model; the seed count,
    length and first seed come from REFLEX_SEEDS, REFLEX_RANDOM_CYCLES and
    REFLEX_SEED_BASE (`make random` sets them)."""
    seeds = int(os.environ.get("REFLEX_SEEDS", "6"))
    cycles = int(os.environ.get("REFLEX_RANDOM_CYCLES", "12000"))
    base = int(os.environ.get("REFLEX_SEED_BASE", "1000"))
    total, per_seed = 0, []
    for seed in range(base, base + seeds):
        fired, distinct = await one_seed(dut, seed, cycles)
        total += fired
        per_seed.append((seed, fired, distinct))
        dut._log.info(f"seed {seed}: {fired} rule firings, {distinct} of "
                      f"{N_STATES * 4} rules exercised, no mismatch")
    write_summary(per_seed, cycles)
    assert total > 100 * seeds, "random programs barely ran; generator is too tame"


def write_summary(per_seed, cycles):
    """test/random_summary.txt, which 'make random' prints: what ran, and how
    much of each random program it reached (the generator's known weakness)."""
    d = sorted(x[2] for x in per_seed)
    med = d[len(d) // 2]
    idle = [x[0] for x in per_seed if x[2] == 0]
    lines = [
        f"random lockstep: {len(per_seed)} seeds ({per_seed[0][0]} to {per_seed[-1][0]}) "
        f"x {cycles} cycles, no mismatch",
        f"  rule firings: {sum(x[1] for x in per_seed)}",
        f"  rules exercised per seed (of {N_STATES * 4}): min {d[0]}, median {med}, max {d[-1]}",
        f"  seeds that fired no rule: {len(idle)}" + (f" ({idle})" if idle else ""),
    ]
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "random_summary.txt")
    with open(out, "w") as f:
        f.write("\n".join(lines) + "\n")
