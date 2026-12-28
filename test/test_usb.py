"""programs/usb_device.rfx against an independent USB low-speed host
(models/usb.py). REFLEX enumerates as a HID boot keyboard: the rules answer
every packet inside the bus turnaround, and the host program here (the
device's firmware, written against the CSR port only) answers the control
requests at its own pace while REFLEX NAKs. Then key reports on endpoint 1,
a SET_REPORT with data, a corrupted data packet, a lost ACK, and the bus at
the minimum inter-packet gap. Lockstep with the reference model is on."""

import cocotb
from cocotb.triggers import Timer

from bench import Bench, program, until
import sigrok
from models import usb as U
from reflex_c import isa as I

SETD, OUTD = 0x020, 0x040
IN_SLOT = {0: 0x700, 1: 0x720}
NAK_A, ACK_A = 0x740, 0x744

DEVICE = [0x12, 0x01, 0x10, 0x01, 0x00, 0x00, 0x00, 0x08, 0x09, 0x12, 0x01, 0x00,
          0x00, 0x01, 0x00, 0x00, 0x00, 0x01]
REPORT = [0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x05, 0x07, 0x19, 0xE0, 0x29, 0xE7,
          0x15, 0x00, 0x25, 0x01, 0x75, 0x01, 0x95, 0x08, 0x81, 0x02, 0x95, 0x01,
          0x75, 0x08, 0x81, 0x01, 0x95, 0x05, 0x75, 0x01, 0x05, 0x08, 0x19, 0x01,
          0x29, 0x05, 0x91, 0x02, 0x95, 0x01, 0x75, 0x03, 0x91, 0x01, 0x95, 0x06,
          0x75, 0x08, 0x15, 0x00, 0x25, 0x65, 0x05, 0x07, 0x19, 0x00, 0x29, 0x65,
          0x81, 0x00, 0xC0]
CONFIG = ([0x09, 0x02, 34, 0x00, 0x01, 0x01, 0x00, 0xA0, 0x32] +
          [0x09, 0x04, 0x00, 0x00, 0x01, 0x03, 0x01, 0x01, 0x00] +
          [0x09, 0x21, 0x11, 0x01, 0x00, 0x01, 0x22, len(REPORT), 0x00] +
          [0x07, 0x05, 0x81, 0x03, 0x08, 0x00, 0x0A])


def req(rt, r, value=0, index=0, length=0):
    return [rt, r, value & 0xFF, value >> 8, index & 0xFF, index >> 8, length & 0xFF, length >> 8]


def other(tog):
    return U.DATA0 if tog == U.DATA1 else U.DATA1


class Firmware:
    """The host program: what a microcontroller or a PC would run on the
    other side of REFLEX's host port. Waits for EVT, reads the reports from
    the RX FIFO, reads SETUP and OUT data from the frame buffer and stages
    IN packets."""

    def __init__(self, b, img):
        self.b, self.img = b, img
        self.requests, self.out_data, self.resets = [], [], 0
        self.address = self.config = None
        self.keys, self.ep1_tog, self.ep1_busy, self.sent_keys = [], U.DATA0, False, []
        self.mode, self.chunks, self.tog = None, [], U.DATA1
        self.done = 0                              # control transfers completed
        self.fifo = []                             # report bytes not yet handled
        self.crash = None

    async def init(self):
        await self.b.fbuf_write(NAK_A, [0x80, U.NAK])
        await self.b.fbuf_write(ACK_A, [0x80, U.ACK])
        for a in IN_SLOT.values():
            await self.b.fbuf_write(a, [0x00])

    async def stage(self, ep, pid, data):
        a = IN_SLOT[ep]
        await self.b.fbuf_write(a + 1, [pid] + list(data))
        await self.b.csr_write(I.CSR_CONST_ADDR, self.img.const_names.index(f"IN{ep}"))
        await self.b.csr_write(I.CSR_CONST_DATA, ((2 + len(data)) << 11) | a)
        await self.b.fbuf_write(a, [0x80])          # the flag, last

    async def run(self):
        try:
            await self._run()
        except BaseException as e:                 # noqa: BLE001 (reported by check_bus)
            self.crash = e
            raise

    async def _run(self):
        b, rep = self.b, self.fifo
        while True:
            while not b.evt:
                await Timer(1, unit="us")
            await b.clear_flags()
            rep += await b.rx_drain()
            # a report's second byte comes 14 cycles after its first: a drain
            # can end between them, so only whole records are taken
            while rep and (rep[0] == 0x00 or len(rep) >= 2):
                pid = rep.pop(0)
                if pid == 0x00:
                    await self.on_reset()
                    continue
                b1 = rep.pop(0)
                if pid == U.SETUP:
                    await self.on_setup()
                elif pid == U.OUT:
                    await self.on_out()
                elif pid == U.IN and b1 >> 7:
                    self.sent_keys.append(self.keys.pop(0))
                    self.ep1_tog, self.ep1_busy = other(self.ep1_tog), False
                elif pid == U.IN:
                    await self.on_in0()
            if self.config and self.keys and not self.ep1_busy:
                self.ep1_busy = True
                await self.stage(1, self.ep1_tog, self.keys[0])

    async def on_reset(self):
        self.resets += 1
        self.address = self.config = None
        self.ep1_tog, self.ep1_busy, self.mode = U.DATA0, False, None
        for a in IN_SLOT.values():
            await self.b.fbuf_write(a, [0x00])

    async def on_setup(self):
        pkt = await self.b.fbuf_read(SETD, 11)
        assert pkt[0] == U.DATA0 and U.crc16_ok(pkt), f"SETUP data {pkt}"
        r = pkt[1:9]
        self.requests.append(r)
        rt, rq, val, ln = r[0], r[1], r[2] | r[3] << 8, r[6] | r[7] << 8
        self.tog, self.req = U.DATA1, r
        if rt & 0x80:                                  # control read
            data = {(0x06, 0x01): DEVICE, (0x06, 0x02): CONFIG,
                    (0x06, 0x22): REPORT}[(rq, val >> 8)][:ln]
            self.chunks = [data[k:k + 8] for k in range(0, len(data), 8)]
            if len(data) % 8 == 0 and len(data) < ln:
                self.chunks.append([])                 # ends the data stage
            self.mode = "in"
            await self.stage(0, self.tog, self.chunks[0])
        elif ln:                                       # control write with data
            self.mode, self.left = "out", ln
        else:
            await self.request_done(r)

    async def request_done(self, r):
        """A control write's data (if any) is in: act, then the status stage."""
        if r[1] == 0x05:
            self.address = r[2]
        elif r[1] == 0x09 and r[0] == 0x00:
            self.config = r[2]
        self.mode = "status_in"
        await self.stage(0, U.DATA1, [])

    async def on_out(self):
        if self.mode == "out":
            n = min(8, self.left)
            pkt = await self.b.fbuf_read(OUTD, 1 + n)
            if pkt[0] == self.tog:                     # not a repeat
                self.out_data.append(pkt[1:])
                self.left -= n
                self.tog = other(self.tog)
            if self.left == 0:
                await self.request_done(self.req)
        elif self.mode == "status_out":
            self.mode = None
            self.done += 1

    async def on_in0(self):
        if self.mode == "in":
            self.chunks.pop(0)
            self.tog = other(self.tog)
            if self.chunks:
                await self.stage(0, self.tog, self.chunks[0])
            else:
                self.mode = "status_out"
        elif self.mode == "status_in":
            self.mode = None
            self.done += 1


async def setup(dut, gap_bits=4):
    b = Bench(dut)
    await b.start()
    img = program("usb_device.rfx")
    await b.load(img, run=False)
    fw = Firmware(b, img)
    await fw.init()
    await b.run()
    host = U.UsbHost(dut, b.pull, gap_bits)
    cocotb.start_soon(host.run())
    cocotb.start_soon(fw.run())
    await Timer(20, unit="us")
    await host.reset()
    return b, fw, host


async def enumerate_keyboard(host, fw):
    """The host model enumerates the device as a PC would: descriptors,
    SET_ADDRESS, SET_CONFIGURATION, SET_IDLE, the HID report descriptor."""
    got = await host.control_in(0, req(0x80, 0x06, 0x0100, 0, 64))
    assert got == DEVICE, f"device descriptor {got}"
    await host.control_out(0, req(0x00, 0x05, 7))                  # SET_ADDRESS 7
    assert fw.address == 7
    assert await host.control_in(7, req(0x80, 0x06, 0x0100, 0, 18)) == DEVICE
    assert await host.control_in(7, req(0x80, 0x06, 0x0200, 0, 9)) == CONFIG[:9]
    assert await host.control_in(7, req(0x80, 0x06, 0x0200, 0, 255)) == CONFIG
    await host.control_out(7, req(0x00, 0x09, 1))                  # SET_CONFIGURATION 1
    await host.control_out(7, req(0x21, 0x0A, 0, 0))               # SET_IDLE
    assert await host.control_in(7, req(0x81, 0x06, 0x2200, 0, len(REPORT))) == REPORT
    assert fw.config == 1


async def check_bus(host, b, fw):
    assert fw.crash is None, f"firmware: {fw.crash!r}"
    assert not host.errors, host.errors
    assert host.turnaround and 2 <= min(host.turnaround) and max(host.turnaround) <= 7.5, \
        f"turnaround {min(host.turnaround):.2f} to {max(host.turnaround):.2f} bit times"
    assert all(1250 <= w <= 1500 for w in host.eop_ns), f"EOP SE0 {set(round(w) for w in host.eop_ns)} ns"
    assert b.error == 0
    await sigrok_usb(b, host)


# sigrok's usb_signalling + usb_packet decoders (low speed) read every packet
# on D+/D-, recompute its CRC5 or CRC16, and give a one-line summary; the
# summaries must be the packets in the host model's log, in bus order, and a
# CRC sigrok finds wrong shows as "CRC5 ERROR" / "CRC16 ERROR"
USB_ANN = "usb_packet=crc5-err:crc16-err:" + ":".join(
    "packet-" + p for p in ("out", "in", "sof", "setup", "data0", "data1", "data2",
                            "mdata", "ack", "nak", "stall", "nyet", "pre", "err",
                            "split", "ping", "reserved", "invalid"))
_PID = {U.OUT: "OUT", U.IN: "IN", U.SETUP: "SETUP", U.DATA0: "DATA0", U.DATA1: "DATA1",
        U.ACK: "ACK", U.NAK: "NAK", U.STALL: "STALL"}


def usb_summary(pkt):
    """A packet (PID first, CRC last) as sigrok's usb_packet summarises it;
    a data packet whose CRC16 is wrong (the bad-CRC test sends one) comes
    after sigrok's error (which it gives first)."""
    pid = _PID[pkt[0]]
    if pid in ("OUT", "IN", "SETUP"):
        addr, ep = pkt[1] & 0x7F, (pkt[1] >> 7) | ((pkt[2] & 0x07) << 1)
        return [f"{pid} ADDR {addr} EP {ep}"]
    if pid.startswith("DATA"):
        body = "".join(f" {v:02X}" for v in pkt[1:-2])
        return ([] if U.crc16_ok(pkt) else ["CRC16 ERROR"]) + [f"{pid} [{body} ]"]
    return [pid]


async def sigrok_usb(b, host):
    if not sigrok.ENABLED:
        return
    await Timer(20, unit="us")                  # idle after the last packet: sigrok closes it
    want = []
    for kind, pkt in host.log:
        if kind in ("tx", "rx"):
            want += usb_summary([int(x, 16) for x in pkt])
    b.sigrok("usb_signalling", {"dp": "uio0", "dm": "uio1"}, USB_ANN, want,
             {"signalling": "low-speed"}, stack=[("usb_packet", {"signalling": "low-speed"})],
             parse=lambda t: t.split(":")[0] if "ERROR" in t else t)


@cocotb.test()
async def usb_enumerates_as_keyboard(dut):
    """Reset, device descriptor at address 0, SET_ADDRESS, descriptors at the
    new address (the 34-byte configuration and the 63-byte report descriptor
    take 5 and 8 IN packets), SET_CONFIGURATION, SET_IDLE. The host's packets
    come at the minimum gap of 2 bit times. While the firmware works, REFLEX
    NAKs and the host retries."""
    b, fw, host = await setup(dut, gap_bits=2)
    await enumerate_keyboard(host, fw)
    await until(lambda: fw.done == 8)
    assert fw.resets == 1, "one bus reset; the keep-alives are not resets"
    assert fw.done == 8 and len(fw.requests) == 8
    assert host.nak > 0, "the firmware is slower than the bus: REFLEX NAKed"
    await check_bus(host, b, fw)


@cocotb.test()
async def usb_keyboard_reports(dut):
    """After enumeration, key reports on endpoint 1 (interrupt IN): 'h', 'i',
    released, with DATA0/DATA1 alternating. Polls with nothing staged get
    NAK."""
    b, fw, host = await setup(dut)
    await enumerate_keyboard(host, fw)
    keys = [[0, 0, 0x0B, 0, 0, 0, 0, 0], [0, 0, 0x0C, 0, 0, 0, 0, 0], [0] * 8]
    fw.keys += [list(k) for k in keys]
    got, tog = [], U.DATA0
    for _ in keys:
        pid, d = await host.in_(7, 1, tog)
        got.append(d)
        tog = other(tog)
    assert got == keys
    for _ in range(3):
        await host.send(U.token(U.IN, 7, 1))
        assert await host.recv() == [U.NAK]
    assert fw.sent_keys == keys
    await check_bus(host, b, fw)


@cocotb.test()
async def usb_set_report_with_data(dut):
    """SET_REPORT (the keyboard LEDs): SETUP, an OUT data stage with one
    byte (DATA1), then the IN status stage."""
    b, fw, host = await setup(dut)
    await host.control_out(0, req(0x21, 0x09, 0x0200, 0, 1), [0x02])
    await until(lambda: fw.done)
    assert fw.out_data == [[0x02]] and fw.done == 1
    await check_bus(host, b, fw)


@cocotb.test()
async def usb_bad_crc_gets_no_handshake(dut):
    """A SETUP whose DATA0 has a wrong CRC16: REFLEX stays silent (the host
    times out) and does not report it; the host's retry is ACKed."""
    b, fw, host = await setup(dut)
    good = req(0x80, 0x06, 0x0100, 0, 18)
    bad = U.data_packet(U.DATA0, good)
    bad[-1] ^= 0x01
    await host.send(U.token(U.SETUP, 0, 0))
    await host.send(bad)
    try:
        r = await host.recv()
        raise AssertionError(f"answered a bad CRC with {r}")
    except U.Timeout:
        pass
    await Timer(200, unit="us")
    assert fw.requests == [], "a bad packet is not reported"
    assert await host.control_in(0, good) == DEVICE
    assert len(fw.requests) == 1
    await check_bus(host, b, fw)


@cocotb.test()
async def usb_lost_ack_resends(dut):
    """The host's ACK after an IN data packet is lost: REFLEX keeps the
    packet staged and sends it again, same toggle, on the next IN; the
    firmware sees one completed IN, not two."""
    b, fw, host = await setup(dut)
    await host.setup(0, req(0x80, 0x06, 0x0100, 0, 8))
    while True:                                   # IN until data, but do not ACK it
        await host.send(U.token(U.IN, 0, 0))
        r = await host.recv()
        if r != [U.NAK]:
            break
        await Timer(20, unit="us")
    assert r[0] == U.DATA1 and r[1:-2] == DEVICE[:8]
    await Timer(30, unit="us")                    # REFLEX times out waiting for the ACK
    pid, d = await host.in_(0, 0, U.DATA1)        # the same packet again, ACKed
    assert (pid, d) == (U.DATA1, DEVICE[:8])
    await host.out(0, 0, U.DATA1, [])
    await until(lambda: fw.done)
    assert fw.done == 1 and fw.mode is None
    await check_bus(host, b, fw)
