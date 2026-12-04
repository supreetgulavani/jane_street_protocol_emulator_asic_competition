"""Subroutines and the START register (review item 10).

A rule with the link bit calls a state and saves the calling state + 1 as the
return state; '-> return' goes back there, '| cond -> return2' to the second
exit. START picks the state that init starts from, so two programs can sit in
the rule memory at once. Lockstep with the reference model is on.
"""

import cocotb
from cocotb.triggers import RisingEdge

from bench import Bench
from reflex_c import compile_text, isa as I


PROG = """
clock 60MHz
pin y = out[0] idle 0
pin z = out[1] idle 0
const T = 1us
state MAIN:
  on host_go: cnt = 3 -> FIRST
state FIRST:
  on always: call PULSE -> AGAIN
state AGAIN:
  on always: drive z 1; call PULSE -> LAST
state LAST:
  on always: call COUNT -> DONE else SHORT
state DONE:
  on always: drive z 0; event -> MAIN
state SHORT:
  on always: error; event -> MAIN
state PULSE:
  on always: drive y 1; timer A = T -> P2
state P2:
  on timer A: drive y 0 -> return
state COUNT:
  on always: cnt-- -> return | cnt==0 -> return2
state OTHER:
  on host_go: drive z 1; event -> OTHER
"""


async def count_rises(b, stop, counts):
    prev = (b.out(0), b.out(1))
    while not stop:
        await RisingEdge(b.dut.clk)
        cur = (b.out(0), b.out(1))
        for k in (0, 1):
            if cur[k] and not prev[k]:
                counts[k] += 1
        prev = cur


@cocotb.test()
async def subroutine_called_from_two_places(dut):
    """One PULSE subroutine is called from FIRST and from AGAIN and comes back
    to each caller's own continuation (AGAIN, then LAST); COUNT returns to its
    first exit (cnt not yet 0) or its second ('return2'). The link register
    reads back in START[13:8]."""
    b = Bench(dut)
    await b.start()
    img = compile_text(PROG)
    n = img.state_num
    assert n["MAIN"] == 0 and n["AGAIN"] == n["FIRST"] + 1 and n["LAST"] == n["AGAIN"] + 1
    assert n["DONE"] % 2 == 0 and n["SHORT"] == n["DONE"] + 1
    await b.load(img)
    stop, counts = [], [0, 0]
    cocotb.start_soon(count_rises(b, stop, counts))
    await b.go()
    await b.wait_evt(timeout=5000)
    stop.append(1)
    assert counts == [2, 1], f"pulses on y, z: {counts}"
    assert b.out(1) == 0 and b.error == 0, "COUNT took the wrong exit"
    assert await b.csr_read(I.CSR_START) == n["DONE"] << 8, "link register"

    # cnt = 1 when COUNT runs: it now returns through return2, to SHORT
    await b.clear_flags()
    src = PROG.replace("cnt = 3", "cnt = 1")
    await b.load(compile_text(src))
    await b.go()
    await b.wait_evt(timeout=5000)
    assert b.error == 1, "COUNT should have returned to its second exit"


@cocotb.test()
async def start_register_picks_the_entry_state(dut):
    """With START set to OTHER, init starts there: the same image now runs the
    second program (z high, no pulses on y)."""
    b = Bench(dut)
    await b.start()
    img = compile_text(PROG)
    await b.csr_write(I.CSR_START, img.state_num["OTHER"])
    await b.load(img)
    stop, counts = [], [0, 0]
    cocotb.start_soon(count_rises(b, stop, counts))
    await b.go()
    await b.wait_evt(timeout=5000)
    stop.append(1)
    assert counts == [0, 1] and b.out(1) == 1, f"pulses on y, z: {counts}"
    assert await b.csr_read(I.CSR_START) == img.state_num["OTHER"]
