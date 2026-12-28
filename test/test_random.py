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

A second, structured generator (structured_programs_lockstep) fixes what the
first one leaves out. Every state's first rule leaves it once timer B has
run out (and reloads B), so no program gets stuck. The lane is set up as a loopback on a uio pin with a
random line code, stuffing, end pattern, CRC and frame options, and rules
start and stop it. The frame buffer is filled with the same random bytes
in the SRAM model and in the reference model, so rules may load from it,
and the host reads and writes it and starts slot frames while the lane and
the rules use it. REFLEX_SSEEDS (default 6) sets its seed count.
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


async def pin_noise(b, dut, rnd, stop, quiet=0):
    """Random edges on the inputs and uio lines; a uio line in `quiet` is
    left alone 9 times out of 10."""
    while not stop:
        for _ in range(rnd.choice([1, 1, 2, 3, 5, 9, 30])):
            await RisingEdge(dut.clk)
        if rnd.random() < 0.5:
            b.ui = (b.ui & 0x07) | ((((b.ui >> 3) ^ (1 << rnd.randrange(5))) & 0x1F) << 3)
            dut.ui_raw.value = b.ui
        else:
            k = rnd.randrange(8)
            if (quiet >> k) & 1 and rnd.random() < 0.9:
                continue
            b.ext_low ^= 1 << k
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


def write_summary(per_seed, cycles, name="random_summary.txt", title="random lockstep"):
    """test/random_summary*.txt, which 'make random' prints: what ran, and how
    much of each random program it reached."""
    d = sorted(x[2] for x in per_seed)
    med = d[len(d) // 2]
    idle = [x[0] for x in per_seed if x[2] == 0]
    lines = [
        f"{title}: {len(per_seed)} seeds ({per_seed[0][0]} to {per_seed[-1][0]}) "
        f"x {cycles} cycles, no mismatch",
        f"  rule firings: {sum(x[1] for x in per_seed)}",
        f"  rules exercised per seed (of {N_STATES * 4}): min {d[0]}, median {med}, max {d[-1]}",
        f"  seeds that fired no rule: {len(idle)}" + (f" ({idle})" if idle else ""),
    ]
    if len(per_seed[0]) > 3:
        st = sorted(x[3] for x in per_seed)
        lines.append(f"  states visited per seed (of {N_STATES}): min {st[0]}, "
                     f"median {st[len(st) // 2]}, max {st[-1]}")
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
    with open(out, "w") as f:
        f.write("\n".join(lines) + "\n")



# ------------------------------------------------ structured generator
PROGRESS_CONST = 15          # constant used by every state's progress rule
LOOP_PIN = 5                 # uio[5]: the lane's TX and RX pin (loopback)


def _random_rule(rnd, st, with_mem):
    """One rule of a structured program: random fields, biased towards
    triggers that come and actions that use the lane and frame buffer."""
    f = I.unpack(rnd.getrandbits(64))
    roll = rnd.random()
    if roll < 0.35:
        f["src"] = I.SRC_PIN0 + rnd.randrange(I.N_PINS)
    elif roll < 0.55:
        f["src"] = rnd.choice([I.SRC_TMRA, I.SRC_TMRB])
        f["evt"] = rnd.choice([I.EVT_RISE, I.EVT_HIGH, I.EVT_LOW])
    elif roll < 0.75:
        f["src"] = rnd.choice([I.SRC_LANE_DONE, I.SRC_LANE_BYTE, I.SRC_LANE_END,
                               I.SRC_LANE_ERR])
    elif roll < 0.95:
        f["src"] = rnd.choice([I.SRC_CNTZ, I.SRC_TXNE, I.SRC_MATCH, I.SRC_TXLAST,
                               I.SRC_CRC_OK, I.SRC_LANE_BUSY, I.SRC_PARITY])
        f["evt"] = rnd.choice([I.EVT_HIGH, I.EVT_LOW])
    else:
        f["src"] = rnd.choice([I.SRC_GO, I.SRC_ALWAYS])
    if rnd.random() < 0.6:
        f["qual_en"] = 0
    elif rnd.random() < 0.4:
        f["qual_src"] = rnd.choice([I.QUAL_CNTZ, I.QUAL_MATCH, I.QUAL_TXNE])
    if rnd.random() < 0.6:
        f["tmr_cond"] = 0
    # timer B paces the progress rules: random rules leave it alone
    if f["tmr_op"] in (I.T_B_CONST, I.T_B_MEAS, I.T_B_MEAS_HALF, I.T_B_MEAS_DBL,
                       I.T_CAPTURE_B_CONST, I.T_STOP_B, I.T_B_ADD):
        f["tmr_op"] = rnd.choice([I.T_A_CONST, I.T_A_ADD, I.T_NONE])
    f["lane_op"] = rnd.choice([I.L_TX, I.L_TX_CRC, I.L_ABORT, I.L_RX, I.L_RX_STOP,
                               I.L_CRC_RESET]) if rnd.random() < 0.35 else I.L_NONE
    if not with_mem and f["mem_op"] == I.M_LOAD:
        f["mem_op"] = I.M_STORE
    elif with_mem and rnd.random() < 0.5:
        f["mem_op"] = I.M_NONE
    # without the fill nothing may read the buffer: the SRAM keeps what earlier
    # tests and seeds left in it over a reset, and the model starts at 0. A
    # slot TX ('ptr' with a TX op) reads it; a slot RX only writes it.
    if (not with_mem and f["mem_op"] == I.M_PTR
            and f["lane_op"] in (I.L_TX, I.L_TX_CRC)):
        f["mem_op"] = I.M_NONE
    f["link"] = 0
    f["next"] = st if rnd.random() < 0.5 else rnd.randrange(N_STATES)
    f["f_halt"] = 1 if rnd.random() < 0.005 else 0
    return f


def structured_program(rnd, with_mem):
    words = []
    order = list(range(N_STATES))
    rnd.shuffle(order)
    succ = {order[i]: order[(i + 1) % N_STATES] for i in range(N_STATES)}
    for st in range(N_STATES):
        # rule 0, first in priority: progress. When timer B is stopped, reload
        # it and go on round a cycle through every state; the random rules 1
        # to 3 run meanwhile (and may jump anywhere).
        nxt = succ[st]
        words.append(I.pack(src=I.SRC_TMRB, evt=I.EVT_HIGH,
                            tmr_op=I.T_B_CONST, const_idx=PROGRESS_CONST, next=nxt,
                            f_event=rnd.getrandbits(1),
                            lane_op=rnd.choice([I.L_NONE, I.L_NONE, I.L_TX, I.L_RX])))
        for r in range(3):
            f = _random_rule(rnd, st, with_mem)
            if r == 0 and rnd.random() < 0.2:
                f.update(src=I.SRC_LANE_BUSY, evt=I.EVT_HIGH)      # while the lane works
            if r == 2 and rnd.random() < 0.3:
                # a busy rule: the frame buffer every other cycle, in this state
                f.update(src=I.SRC_ALWAYS, qual_en=0, tmr_cond=0, next=st, f_halt=0,
                         mem_op=rnd.choice([I.M_LOAD, I.M_STORE] if with_mem else [I.M_STORE]))
            words.append(I.pack(**f))
    consts = [rnd.choice([0, 1, 2, 3, 5, 9, 17, 40, 200, rnd.getrandbits(11),
                          rnd.getrandbits(16)]) for _ in range(15)]
    consts.append(rnd.randrange(30, 400))               # progress delay, in cycles
    od = rnd.getrandbits(8) & ~(1 << LOOP_PIN)
    cfg = I.cfg_word(od, rnd.getrandbits(8) & ~(1 << LOOP_PIN), rnd.getrandbits(13),
                     rnd.getrandbits(1))
    return words, consts, cfg, rnd.getrandbits(16)


def random_lane(rnd):
    """LANE_CFG, LANE_BIT and LANE_SYNC for a loopback on LOOP_PIN."""
    stuff = rnd.randrange(4)
    width = rnd.choice([0, 1, 3, 5, 8, 12, 16, 24, 32, rnd.randrange(1, 33)])
    cfg = I.lane_cfg_word(code=rnd.randrange(4), stuff=stuff,
                          stuff_n=rnd.randrange(2, 8) if stuff else 0,
                          lsb=rnd.getrandbits(1), ch_p=LOOP_PIN, p_en=1,
                          rx_pin=LOOP_PIN if rnd.random() < 0.9 else rnd.randrange(16),
                          end=rnd.randrange(3), crc_width=width,
                          crc_refl=rnd.getrandbits(1), crc_inv=rnd.getrandbits(1))
    period = rnd.choice([2, 2, 3, 3, 4, 5, 8, 12, 20, 40])
    sync = (rnd.getrandbits(8) | ((1 if rnd.random() < 0.2 else 0) << 8)
            | (rnd.choice([0, 0, 1, 2]) << 9) | (rnd.choice([0, 0, 1, 2]) << 13)
            | ((rnd.randrange(1, 8) if rnd.random() < 0.3 else 0) << 16)
            | ((1 if rnd.random() < 0.15 else 0) << 19)
            | ((1 if rnd.random() < 0.15 else 0) << 20))
    return cfg, period, sync


def _sram_memory(dut):
    """The frame buffer's storage: (handle, bytes per element), or None
    (gate level, where the macro's instance path is not kept)."""
    try:
        fr = dut.user_project.u_core.u_frame
    except AttributeError:
        return None
    for path, per in ((("u_sram", "i_SRAM_1P_behavioral_bm_bist", "memory"), 8),
                      (("mem",), 1)):
        h = fr
        try:
            for name in path:
                h = getattr(h, name)
            h[0]
            return h, per
        except (AttributeError, IndexError, TypeError):
            continue
    return None


async def fill_frame_buffer(b, dut, rnd):
    """The same random bytes in the RTL's SRAM and in the model; False if
    the SRAM cannot be reached (gate level). Then nothing reads the buffer:
    no load_mem, no slot TX, no host reads.
    REFLEX_NO_FILL=1 takes that path on the RTL too, so a gate-level seed
    can be replayed there: the seed then makes the same program."""
    mem = None if os.environ.get("REFLEX_NO_FILL", "0") != "0" else _sram_memory(dut)
    if mem is None:
        return False
    h, per = mem
    data = [rnd.getrandbits(8) for _ in range(I.FBUF_SIZE)]
    for i in range(I.FBUF_SIZE // per):
        h[i].value = sum(data[i * per + k] << (8 * k) for k in range(per))
    b.model.frame.mem[:] = data
    await RisingEdge(dut.clk)
    return True


async def structured_seed(dut, seed, cycles):
    rnd = random.Random(seed)
    b = Bench(dut)
    b.record_fired = True
    await b.start()
    with_mem = await fill_frame_buffer(b, dut, rnd)
    words, consts, cfg, match = structured_program(rnd, with_mem)
    lane_cfg, period, sync = random_lane(rnd)
    await b.csr_write(I.CSR_CTRL, I.CTRL_SRST)
    await b.csr_write(I.CSR_CHAN_CFG, cfg)
    await b.csr_write(I.CSR_MATCH, match)
    await b.csr_write(I.CSR_LANE_CFG, lane_cfg)
    await b.csr_write(I.CSR_LANE_BIT, period)
    await b.csr_write(I.CSR_LANE_SYNC, sync)
    await b.csr_write(I.CSR_CRC_POLY, rnd.getrandbits(32))
    await b.csr_write(I.CSR_CRC_INIT, rnd.getrandbits(32))
    await b.csr_write(I.CSR_CRC_RESIDUE, rnd.getrandbits(32))
    if with_mem and rnd.random() < 0.8:     # a slot TX reads the buffer
        await b.csr_write(I.CSR_FBUF_TX, rnd.randrange(I.FBUF_SIZE)
                          | (rnd.randrange(4, 40) << I.FBUF_LEN_SHIFT) | I.FBUF_LANE)
    if rnd.random() < 0.8:
        await b.csr_write(I.CSR_FBUF_RX, rnd.randrange(I.FBUF_SIZE) | I.FBUF_LANE)
    await b.csr_write(I.CSR_CONST_ADDR, 0)
    for c in consts:
        await b.csr_write(I.CSR_CONST_DATA, c)
    await b.csr_write(I.CSR_RULE_ADDR, 0)
    for w in words:
        await b.csr_write(I.CSR_RULE_LO, w & 0xFFFFFFFF)
        await b.csr_write(I.CSR_RULE_HI, w >> 32)
    await b.run()
    stop = []
    cocotb.start_soon(pin_noise(b, dut, rnd, stop, quiet=1 << LOOP_PIN))
    start = b.cycles
    while b.cycles - start < cycles:
        roll = rnd.random()
        if roll < 0.08:
            await b.csr_read(I.CSR_STATUS)
        elif roll < 0.20:
            await b.csr_write(I.CSR_TX_FIFO, rnd.getrandbits(8)
                              | (I.FIFO_LAST if rnd.random() < 0.2 else 0))
        elif roll < 0.26:
            await b.csr_read(I.CSR_RX_FIFO)
        elif roll < 0.30:
            await b.csr_write(I.CSR_FBUF_ADDR, rnd.randrange(I.FBUF_SIZE))
        elif roll < 0.50:
            await b.csr_write(I.CSR_FBUF_DATA, rnd.getrandbits(8))
        elif roll < 0.70 and with_mem:
            await b.csr_read(I.CSR_FBUF_DATA)
        elif roll < 0.74:
            await b.csr_write(I.CSR_FBUF_TX, rnd.randrange(I.FBUF_SIZE)
                              | (rnd.randrange(0, 40) << I.FBUF_LEN_SHIFT)
                              | (I.FBUF_LANE if with_mem and rnd.random() < 0.7 else 0))
        elif roll < 0.77:
            await b.csr_write(I.CSR_FBUF_RX, rnd.randrange(I.FBUF_SIZE)
                              | (I.FBUF_LANE if rnd.random() < 0.7 else 0))
        elif roll < 0.80:
            await b.csr_read(I.CSR_FBUF_RXCNT)
        elif roll < 0.88:
            await b.csr_write(I.CSR_CTRL, I.CTRL_RUN | I.CTRL_GO)
        elif roll < 0.92:
            await b.csr_write(I.CSR_ERROR, rnd.getrandbits(9))
        elif roll < 0.97:
            await b.csr_write(I.CSR_CTRL, I.CTRL_RUN)          # resume after a halt
        else:
            await b.csr_read(I.CSR_CRC_VALUE)
        await b.cycles_wait(rnd.randrange(1, 8))
    stop.append(1)
    await b.cycles_wait(40)
    states = {s for _, s, _ in b.fired}
    return len(b.fired), len({(s, r) for _, s, r in b.fired}), len(states), with_mem


@cocotb.test()
async def structured_programs_lockstep(dut):
    """Structured random programs (progress rule per state, lane loopback,
    filled frame buffer, host frame-buffer traffic) in lockstep with the
    reference model. REFLEX_SSEEDS and REFLEX_RANDOM_CYCLES scale it."""
    seeds = int(os.environ.get("REFLEX_SSEEDS", "6"))
    cycles = int(os.environ.get("REFLEX_RANDOM_CYCLES", "12000"))
    base = int(os.environ.get("REFLEX_SEED_BASE", "1000"))
    per_seed = []
    for seed in range(base, base + seeds):
        fired, distinct, states, mem = await structured_seed(dut, seed, cycles)
        per_seed.append((seed, fired, distinct, states))
        dut._log.info(f"structured seed {seed}: {fired} rule firings, {distinct} of "
                      f"{N_STATES * 4} rules, {states} of {N_STATES} states"
                      f"{'' if mem else ', frame buffer not filled (nothing reads it)'}, no mismatch")
    write_summary(per_seed, cycles, "random_summary_structured.txt", "structured random")
    assert min(x[3] for x in per_seed) >= N_STATES // 2, "a structured program got stuck"
