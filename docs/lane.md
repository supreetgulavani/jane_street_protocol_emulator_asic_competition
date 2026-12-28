# Serial lane

The lane is a bit-serial transmitter and receiver beside the rule engine
(`src/reflex_lane.sv`), with a 2 KB frame buffer (`src/reflex_frame.sv`).
Both are mirrored cycle for cycle in the reference model, configured by the
compiler's `lane` line, and tested in `test/test_lane.py` and
`test/test_frame.py` (loopback plus decoders written from the standards).
Low-speed USB (`programs/usb_device.rfx`) and 10BASE-T
(`programs/eth_10baset.rfx`) are programs that use it.

The frame buffer is a second `RM_IHPSG13_1P_256x64_c2_bm_bist` (instance
`u_core.u_frame.u_sram`): a byte write uses the macro's bit mask, a read
picks the byte from the 64-bit word. A 1 KB 1024x8 macro was tried first.
Its harden shorted VPWR to VGND; the macro was blamed, but the cause was
the placement: the gap between the two macros was narrower than one stripe
pitch (see `docs/hardening.md`). The 256x64 stayed because it holds a full
1518-byte Ethernet frame. Against the 1024x8 it costs 43,762 um2 more (3.6%
of the tile) and about 3x the energy per access (49.6 / 63.4 pJ read /
write against 15.6 / 19.9), about 0.1 mW for Ethernet at full rate both
ways.

## Why

The competition's stretch goals are low-speed USB and 10 Mbit Ethernet, and
CAN is on its list. None of them can be done by rules alone: they need work on
every bit (line coding, bit stuffing, a CRC) faster or more regularly than a
rule can fire, and Ethernet frames are longer than the FIFOs. The lane is a
small bit-serial engine beside the rule engine: the rules decide *what* and
*when* (frame structure, handshakes, timeouts, which packet to answer), the
lane does *every bit*.

| Protocol | Bit time | Line code | Stuffing | CRC | Frame |
|---|---|---|---|---|---|
| USB low-speed | 1.5 Mbit/s: 40 cycles at 60 MHz | NRZI (0 toggles), differential D+/D- | a 0 after six 1s | CRC5 tokens, CRC16 data, LSB first, inverted | up to 8 data bytes + PID + CRC |
| 10BASE-T | 10 Mbit/s: half-bit 3 cycles at 60 MHz | Manchester, differential TD+/TD- | none | CRC32, LSB first, inverted | 64 to 1518 bytes |
| CAN 2.0A | up to 1 Mbit/s | NRZ, open drain | complement after 5 equal bits | CRC15, MSB first | up to 8 data bytes |
| USB-PD, S/PDIF-like | 300 kbit/s (USB-PD): half-bit 100 cycles | biphase mark (BMC), one wire | none | CRC32 (USB-PD) | (USB-PD's 4b5b symbols are the program's job) |

## Decisions

1. **Clock 60 MHz** (3 Dec 2026; the organizers allow it). 10BASE-T's
   half-bit is 2.5 cycles at 50 MHz, which no counter can make; at 60 MHz
   it is 3. Programs say `clock 60MHz`, and the compiler converts every
   time to cycles.
2. **A second SRAM macro as the frame buffer**, in the otherwise empty
   right half of the tile. Ethernet runs at 1.25 MB/s, more than the host
   link (about 0.75 MB/s streaming) and much more than an 8-byte FIFO can
   absorb, so a frame is staged in memory: the host writes it beforehand
   and the lane sends it, or the lane receives into it and the host reads
   it afterwards.
3. **No wide rule fetch**: dropped to make time.

## Block

```
            +------------------------ lane -------------------------+
 TX FIFO -->|                                                       |
 frame buf->| byte -> shift (LSB/MSB) -> stuff -> line code -> pins  |--> tx_p, tx_n
            |           \-> CRC (bit-serial, up to 32) -/           |
            |                                                       |
 RX FIFO <--| byte <- shift <- unstuff <- decode <- bit clock <- pin |<-- rx
 frame buf<-|           \-> CRC check (residue)                     |
            +-------------------------------------------------------+
                 ^ ops from the executing rule      | events to the matcher
```

- **Bit timer:** cycles per bit (per half-bit in Manchester and BMC), 16 bits,
  at least 2. An NRZ or NRZI receiver needs at least 3: it restarts the
  timer at half a bit on every edge and samples half a bit plus a cycle
  later, so at 2 an edge in every bit comes before the sample (found
  28 Dec 2026; the compiler refuses it).
- **TX:** takes bytes from the TX FIFO or the frame buffer, shifts them out
  LSB or MSB first, inserts stuff bits, line-codes them onto one pin or a
  complementary pair, and can append the CRC (optionally inverted) at the end.
- **RX:** samples one pin; NRZ and NRZI re-align the bit clock on every edge;
  Manchester decodes from the spacing of edges (short = half a bit, long = a
  whole bit), which works at 6 samples per bit. BMC (biphase mark, `code
  bmc`) also decodes from the spacing: a whole bit between changes is a 0,
  two halves a 1, so the polarity of the line does not matter. A gap counts
  as a whole bit above 1.5 half-bits, so each change may be off by up to a
  quarter of a bit (the jittered test uses 22 to 38 cycles for a 30-cycle
  half). The first change after `lane rx` is taken as a bit boundary, so
  start the receiver while the line is idle; a half followed by a whole bit
  is an error, after which the next whole bit puts the receiver back in
  phase. BMC TX starts from 0 (idle the pin at 0): every bit starts with a
  change, a 1 changes again at mid-bit, and one more change closes the last
  bit, after which the line holds (`end hold`: six half-bits; `end none`:
  one) and the lane lets go of the pin. The receiver needs half-bits of at
  most 255 cycles (60 MHz: down to about 120 kbit/s). Removes stuff bits, assembles
  bytes into the RX FIFO or the frame buffer, keeps the CRC, flags a stuffing
  error, and counts bytes. With HDLC flags (stuffing mode 3, below) it also
  finds flags and aborts and starts a new frame at each one.
- **CRC:** one bit-serial LFSR, width 1 to 32, polynomial, initial value,
  bit order and output inversion set by the host. Covers CRC5, CRC15, CRC16,
  CRC32. RX checks the residue.

## How rules use it

The 6 rule bits freed by the re-encoding (57:52) become:

| Bits | Field | Values |
|---|---|---|
| 54:52 | `lane_op` | 0 none, 1 TX (`lane tx`), 2 TX with CRC appended (`lane tx_crc`), 3 abort (`lane abort`), 4 RX (`lane rx`), 5 RX stop (`lane rx_stop`), 6 CRC reset (`crc reset`), 7 free (pass-through needed no encoding: it is the PASS register) |
| 56:55 | `mem_op` | 0 none, 1 `ptr = <const>`, 2 `load_mem` (sr ← mem[ptr++], visible from the next cycle; no other data op in that rule), 3 `store_mem` (mem[ptr++] ← sr after this rule's data op) |
| 57 | `link` | subroutine call and return (`docs/compiler.md`) |

**Slots chosen by the rule.** `lane tx from S`, `lane tx_crc from S` and
`lane rx into S` are the lane op and `ptr = S` in one rule (no new encoding).
The constant is a slot, `{len[4:0], addr[10:0]}`, written
`const S = slot 0x700 len 2`. TX sends `len` bytes from `addr` in the frame
buffer, whatever FBUF_TX says; the lane starts once the first byte is fetched:
3 cycles later than a plain `lane tx` (request, read, byte valid), the same
each time unless a rule access or an RX write takes the port in between. RX
writes from `addr` with FBUF_RXCNT cleared, and the rule pointer is left on
`addr`, so `load_mem` then reads the first byte received (a PID). A plain
`lane tx` / `lane rx`, or a host write of FBUF_TX / FBUF_RX, goes back to
the FIFO or the host's FBUF setting, from its first byte on. Start a slot
TX with the lane idle (after `lane done`): unlike a plain `lane tx`, which
restarts a running frame at once, a slot TX starts the lane only when its
first byte arrives, and a frame still going out would take the slot's
first bytes. This stays a rule for programs to follow (decided 24 Dec
2026): an abort in the RTL would need a new frame buffer proof and another
harden. The compiler does not check it; the frame buffer proof assumes it. The host stages packets in slots
(ACK, NAK, DATA) and can rewrite a slot constant at run time when a DATA
packet changes length; the rules pick the answer within the bus turnaround
without the host (`test_frame.fbuf_rule_chosen_slots`).

TX takes bytes from the TX FIFO until it has sent the byte tagged `last`,
then appends the CRC (with `lane tx_crc`) and the end pattern. A TX FIFO that
runs dry mid-frame stops the lane with an error event. While the lane uses a
FIFO, rules must not `load_tx`/`xchg`/`store_rx`: the lane has priority.

New trigger sources, in free codes 9 to 15:

| `src` | Trigger | Event / level |
|---|---|---|
| 9 | `lane done` | TX finished (data, CRC, end pattern) |
| 10 | `lane byte` | RX pushed a byte into the RX FIFO |
| 11 | `lane end` (`lane flag`) | RX: Manchester or BMC line went idle, frame over (RX stops); an HDLC flag (RX goes on) |
| 12 | `lane error` | TX underrun, RX stuffing error, Manchester or BMC violation, HDLC abort |
| 13 | `crc ok` / `crc bad` | level: RX CRC equals the residue; with HDLC flags, as it was after the last whole byte |
| 14 | `lane busy` / `lane idle` | level |

Registers (15 and 16 are the stream commands):

| Addr | Register | Fields |
|---|---|---|
| 17 | LANE_CFG | [1:0] code (0 NRZ, 1 NRZI, 2 Manchester, 3 BMC), [3:2] stuffing (0 none, 1 a 0 after N ones, 2 the complement after N equal bits, 3 as 1 with HDLC flags on RX, N at most 5), [6:4] N, [7] LSB first, [11:8] TX channel p, [15:12] TX channel n (driven inverted), [16] p on, [17] n on, [21:18] RX pin, [23:22] end (0 none, 1 USB SE0 SE0 J, 2 six slots at 1), [29:24] CRC width, [30] CRC reflected, [31] CRC sent inverted |
| 18 | LANE_BIT | [15:0] cycles per bit (per half-bit in Manchester and BMC) |
| 19, 20, 21 | CRC_POLY, CRC_INIT, CRC_RESIDUE | 32 bits each |
| 22 | LANE_SYNC | [7:0] sync byte, [8] RX hunts for it, [12:9] TX and [15:13] RX bytes at the start not covered by the CRC, [18:16] bits in a frame's first byte (0: 8), [19] TX check, [20] RX ends after a CAN frame (see CAN below) |
| 23 | CRC_VALUE | read: the RX CRC |
| 24 | FBUF_ADDR | [10:0] host pointer into the frame buffer |
| 25 | FBUF_DATA | write: mem[ptr++] ← [7:0]; read: mem[ptr], then ptr++ |
| 26 | FBUF_TX | [10:0] base, [22:11] length, [31] the lane transmits from the buffer (writing it rearms the frame) |
| 27 | FBUF_RX | [10:0] base, [31] the lane receives into the buffer (writing it clears the count) |
| 28 | FBUF_RXCNT | read: bytes received since FBUF_RX was written |

The buffer's one memory port is shared in a fixed order: the executing rule
first (so a program's timing never depends on the rest), then lane RX
writes (through a one-byte holding register), lane TX reads (prefetched one
byte ahead), host writes, host reads.

The compiler writes all of these from one line, for example

    lane code nrzi rate 1.5MHz stuff ones 6 order lsb tx dm dp rx dp crc 16 poly 0xA001 init 0xFFFF residue 0xB001 reflect invert sync 0x80 skip 2 1 end usb

`code` is `nrz`, `nrzi`, `manchester` or `bmc`; with `manchester` and `bmc`
the rate is per bit and the compiler programs half of it. `bmc` refuses
`end usb` (SE0 needs a pair) and warns when a TX pin idles at 1.
`stuff ones 5 flags` is stuffing mode 3 (HDLC flags, next section).

## HDLC flags (stuffing mode 3)

Added 21 Dec 2026, for `programs/hdlc_rx.rfx`. Before it, RX treated a
flag's six 1s as a stuffing error; the program restarted the receiver at
every flag and the host had to send CTRL.go after every frame, so two
frames that shared a flag lost the second.

With `stuff ones N flags` the receiver removes stuff bits as with
`stuff ones N`, and also:

- N+1 ones then a 0 is a flag. It raises `lane end` (written `lane flag`
  in a program); the receiver keeps running.
- N+2 ones is an abort. It raises `lane error`, once: the ones that follow
  (an idle line) are not data and raise nothing more, until a 0.
- At a flag or an abort the bits of the byte being assembled are dropped
  (for a whole-byte frame they are the flag's 0 and first N ones), the CRC
  restarts from its initial value and the skip count reloads, and the next
  data bit is bit 0 of a new frame's first byte. Nothing else changes: the
  bytes keep going to the RX FIFO or the frame buffer, so frames sharing a
  flag, idle flags and idle ones need nothing from the rules.
- `crc ok` reads the CRC check as it stood the cycle after the last whole
  byte (a flag is only recognised once its first N+1 bits have gone through
  the CRC). A flag restarts the CRC but leaves this level alone, so `crc
  ok` after `lane flag` says whether the frame that just ended was good.
  It reads `crc bad` after `lane rx` until the first byte.

TX is the same as `stuff ones N`: a program sends flags by sending them
outside the lane (`programs/hdlc_tx.rfx`). N is at most 5 because the
receiver counts up to N+2 in its 3-bit run counter. A frame that is not a
whole number of bytes is not detected as such: up to N+1 extra bits are
dropped with the flag, more make one more byte, which the CRC check then
almost always fails.

The cost is 101 generic cells and 2 flops in the lane (the run counter's
extra states, the realign, and the CRC check taken after each byte); the
mode reuses the free stuffing code 3 and the `lane end` and `lane error`
events, so the matcher is unchanged.

A note found while testing: Icarus shares a function's variables between
the processes that call it, so the TX and RX CRC steps are two separate
functions; with one shared function, a cycle in which both stepped froze the
simulator in a zero-time loop.

## What each protocol then looks like

- **10BASE-T:** built (7 Dec 2026) as `programs/eth_10baset.rfx`, half
  duplex, with no lane change (34 states, 13 constants). TD+ and TD- are the
  lane's complementary pair, idle both low; RD is one input from a
  comparator on the RX pair. The host writes the preamble and SFD once, a
  frame after them, FBUF_TX, and a byte into the TX FIFO; the rules wait
  for 9.6 us of quiet on RD (the gap restarts on every falling edge), take
  the byte and start `lane tx_crc`, which appends the FCS and ends with
  TP_IDL (`end hold`: 300 ns high). The request is a FIFO byte rather than
  CTRL.go because a level cannot be missed: if a frame arrives first, the
  rules receive it and the request waits. A rising edge on RD while
  sending starts a 400 ns check: a second one means the partner is
  sending too (its preamble rises every 200 ns; a link pulse rises once),
  so the rules abort, jam 32 bits (`lane tx from` the first four preamble
  bytes) and report; the host backs off. Receiving: the lane hunts for the
  SFD into a 1536-byte slot; the first `lane byte` starts timer B, and
  twice T_CAP (1528 byte times) later the rules stop the lane, so a long
  frame can never write past the slot. A good FCS hands the slot to the
  host until CTRL.go (the length is FBUF_RXCNT, which the next `lane rx
  into` clears). Link pulses (116.7 ns: the 7 cycles of a state change)
  every 15 ticks of timer A (16 ms); the counter keeps ticking in every
  state that lasts, so receiving cannot hold the pulses back. Link
  integrity uses one frame-buffer byte as a shift register: each of the
  partner's pulses or frames writes 0xFF, each of ours shifts a 0 in, and
  bit 7 (the MATCH register) is "heard lately": down after 8 of ours
  (112 to 128 ms), reported both ways. A partner's link pulse is told from
  a frame by the lane itself: it ends RX (`lane idle`) without a byte.
- **USB low-speed device:** built (7 Dec 2026) as `programs/usb_device.rfx`,
  with no lane change: endpoint 0 (control) and endpoint 1 (interrupt IN),
  enough for a HID keyboard. Each packet is received into a slot
  (`lane rx into`); the rules end it on SE0 (both lines low: the lane's NRZI
  receiver has no EOP detection of its own), read the PID with `load_mem`
  and decode it a bit at a time (bit 7 of the received byte is ~PID[3]; one
  shift brings ~PID[2] there), and answer 2 bit times after the EOP from a
  slot the host staged (`lane tx from` ACK or NAK, `lane tx_crc from` a DATA
  packet), all without the host in the loop. An IN slot's first byte, the
  SYNC 0x80, doubles as its "staged" flag: the rules send the packet if it
  is set and NAK if not, and clear it (`store_mem` of 0x00) when the USB host
  ACKs. Every finished transaction leaves the token's PID and endpoint byte
  in the RX FIFO for the host, which runs enumeration at its own pace while
  REFLEX NAKs. With REFLEX plugged straight into a host port it is the only
  device on its bus, so the address is not checked.
  Found while testing: the lane must be armed only while the line is J. Armed
  during an SE0, the SE0-to-J edge and the first J decode as 0 then 1, which
  the hunt (its register cleared to 0 by `lane rx`) takes for SYNC 0x80.
- **CAN:** NRZ, open drain, CRC15, stuffing after 5 equal bits. Built
  (6 Dec 2026) as `programs/can_node.rfx`; it needed three lane additions,
  because a CAN frame is not whole bytes (SOF to DLC is 19 bits, the CRC 15)
  and only the lane knows which bit it is sending:
  - `first 3` (LANE_SYNC[18:16]): a frame's first byte has 3 bits, its low
    3 in send order (TX); RX gives the first byte the same way, right-aligned.
    The rest of the header (ID, RTR, IDE, r0, DLC) is then 2 whole bytes.
  - `check` (LANE_SYNC[19]): at the middle of every bit sent the RX pin must
    show the level sent; if not, TX stops and raises the lane error event.
    Reading 0 after sending a recessive 1 is lost arbitration; the RX side
    goes on receiving the winner's frame.
  - `frame can` (LANE_SYNC[20]): RX takes the DLC from the third byte (none
    for a remote frame, at most 8), counts the data and CRC bits, and raises
    `lane end` at the sample point of the last CRC bit, or of the stuff bit
    after it; the rules time the ACK slot from there. The CRC bits are not
    stored. An extended frame (IDE 1) stops RX with the lane error event;
    the third header byte, IDE set, is still stored.
  Found while testing (27 Dec 2026): a stuff error raises the lane error
  event but does not stop RX (the bad bit counts as the stuff bit), so
  once the sender lets go the idle line arrives as data. `can_node` now
  stops the receiver (`lane rx_stop`) on a lane error while it receives;
  before, the bus log got a stray byte after a stuff error.

## Verification

Same as everything else: the reference model gets the lane too (lockstep on
every clock edge); bus models for a USB host and a 10BASE-T receiver and
transmitter in `test/models`; CRCs checked against Python's `binascii` and
the standards' test vectors. A formal proof of the lane alone
(`formal/reflex_lane.sby`, run by `make formal`): the CRC matches a
bit-by-bit reference LFSR on TX and RX; the appended CRC has the right
length, order and inversion; stuffing never leaves more than N equal bits
(N ones) on the wire, and RX drops every stuff bit and reports every run
longer than N; with HDLC flags, every bit is classified from the run of
ones before it (data, stuff bit, flag, abort, the ones after an abort),
and a flag or an abort drops the partial byte and restarts the CRC, and
`crc ok` is the check after the last byte; every Manchester bit has its mid-bit transition; BMC changes
the line at every bit boundary (stuff bits and the change that closes the
last bit included), at mid-bit for a 1 and not for a 0, and holds it through
the end pattern; TX never
stops without a done or error event; RX pushes nothing after a stop.
A second proof covers the frame buffer (`formal/reflex_frame.sby`): one
port user per cycle, the rule never waits, RX and TX bytes neither lost nor
invented and in address order, `last` on the final byte only, every host
request served within 6 cycles. Results and the mutants are in
`docs/verification.md`.
