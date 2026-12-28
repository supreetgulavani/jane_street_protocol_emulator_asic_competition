"""WS2812B LED strip driver on REFLEX: a protocol it was not designed for.

programs/ws2812.rfx was written from the datasheet after the RTL was done;
the wire is checked by test/models/ws2812.py, which applies the datasheet's
timing windows, in lockstep with the reference model.
"""

import cocotb
from cocotb.triggers import RisingEdge

from bench import CLOCK_HZ, Bench, program
from models import ws2812

NS = 1e9 / CLOCK_HZ


async def capture(dut, box):
    while True:
        await RisingEdge(dut.clk)
        box.append((int(dut.uo_out.value) >> 3) & 1)


@cocotb.test()
async def ws2812_three_leds(dut):
    """Three LEDs (9 bytes: more than the 8-byte FIFO, so the host feeds it
    while the strip is being sent), then the latch. Every pulse inside the
    datasheet's windows, colours as sent."""
    leds = [0xFF, 0x00, 0x80, 0x01, 0x7F, 0xAA, 0x55, 0xC3, 0x3C]
    b = Bench(dut)
    await b.start()
    await b.load(program("ws2812.rfx"))
    box = []
    cocotb.start_soon(capture(dut, box))
    await b.tx_push(*leds)
    await b.wait_evt(timeout=200_000)
    await b.cycles_wait(100)
    frames, bad = ws2812.decode(box, NS)
    assert bad == [], f"timing outside the datasheet: {bad[:5]}"
    assert frames == [leds], f"decoded {frames}"
    assert b.error == 0
    # sigrok's rgb_led_ws281x: one colour per LED, sent G, R, B
    b.sigrok("rgb_led_ws281x", {"din": "out0"}, "rgb_led_ws281x=rgb",
             [f"#{r:02x}{g:02x}{bl:02x}" for g, r, bl in zip(leds[0::3], leds[1::3], leds[2::3])],
             parse=None)
    highs = sorted({round(n * NS) for lvl, n in _runs(box) if lvl})
    dut._log.info(f"WS2812: {len(leds)} bytes, high pulses {highs} ns")


def _runs(line):
    out, start = [], 0
    for i in range(1, len(line) + 1):
        if i == len(line) or line[i] != line[start]:
            out.append((line[start], i - start))
            start = i
    return out
