"""Rule-word layout and machine constants, shared by the compiler and the model.

The RTL decodes the same fields on its own: triggers in src/reflex_rules.sv,
actions in src/reflex_core.sv.

Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
Last change: 12/21/2026
"""

N_STATES = 64
RULES_PER_STATE = 4
N_RULES = N_STATES * RULES_PER_STATE
N_CONST = 16
FIFO_DEPTH = 8

# Latency facts the compiler reasons with (all in clock cycles)
LATENCY = 4          # pin edge -> pin response, engine armed
FILTER_DELAY = 4     # extra cycles on a pin with the glitch filter on
BUSY_STAY = 1        # non-armed cycles after a rule that stays in its state
BUSY_MOVE = 6        # non-armed cycles after a rule that changes state
MIN_TIMER_STAY = BUSY_STAY + 1   # smallest exact timer period, same state
MIN_TIMER_MOVE = BUSY_MOVE + 1   # smallest exact timer period across a fetch

# rule word fields: name -> (lsb, width) 
FIELDS = {
    "src":       (0, 5),
    "evt":       (5, 2),
    "qual_en":   (7, 1),
    "qual_src":  (8, 4),
    "qual_lvl":  (12, 1),
    "tmr_cond":  (13, 2),
    "p1_ch":     (15, 4),
    "p1_op":     (19, 3),
    "p2_ch":     (22, 4),
    "p2_op":     (26, 3),
    "data_op":   (29, 3),
    "smp_src":   (32, 4),
    "cnt_op":    (36, 2),
    "tmr_op":    (38, 4),
    "const_idx": (42, 4),
    "next":      (46, 6),
    "lane_op":   (52, 3),   # serial lane operation (bits freed by next | 1)
    "mem_op":    (55, 2),   # frame buffer: 1 ptr <- const, 2 sr <- mem[ptr++], 3 mem[ptr++] <- sr
    "link":      (57, 1),   # 1: call next (link <- state + 1), or with next = 63: return
    "alt_cond":  (58, 2),
    "f_event":   (60, 1),
    "f_error":   (61, 1),
    "f_halt":    (62, 1),
    "f_alt_only": (63, 1),
}
assert sum(w for _, w in FIELDS.values()) == 64

# trigger sources (src)
SRC_NEVER, SRC_ALWAYS, SRC_TMRA, SRC_TMRB = 0, 1, 2, 3
SRC_CNTZ, SRC_GO, SRC_TXNE, SRC_MATCH = 4, 5, 6, 7
SRC_TXLAST = 8          # the byte last loaded from the TX FIFO was tagged 'last'
SRC_LANE_DONE, SRC_LANE_BYTE, SRC_LANE_END, SRC_LANE_ERR = 9, 10, 11, 12   # lane events
SRC_CRC_OK, SRC_LANE_BUSY = 13, 14                                         # lane levels
SRC_PARITY = 15         # level: the parity bit (reflex_data); high odd, low even
SRC_PIN0 = 16            # 16..23 = uio[0..7], 24..28 = in[0..4]
N_PINS = 13              # pin index 0..7 = uio, 8..12 = in / out

EVT_RISE, EVT_FALL, EVT_HIGH, EVT_LOW = 0, 1, 2, 3

# qualifier sources (qual_src): 0..12 pins, then pseudo-pins
QUAL_CNTZ, QUAL_MATCH, QUAL_TXNE = 13, 14, 15

TC_NONE, TC_A_ELAPSED, TC_B_ELAPSED, TC_A_RUNNING = 0, 1, 2, 3

# pin ops
P_NONE, P_LOW, P_HIGH, P_RELEASE, P_TOGGLE, P_DATA, P_NEXT, P_SAMPLE = range(8)

# data ops
D_NONE, D_SHIFT, D_LOAD_TX, D_STORE_RX, D_XCHG, D_LOAD_CONST, D_LOAD_MEAS, D_STORE_RX_LAST = range(8)

# sample sources (smp_src): 0..12 pins, then constants / data bit
SMP_ZERO, SMP_ONE, SMP_DATA = 13, 14, 15

C_NONE, C_DEC, C_LOAD8, C_LOAD_CONST = range(4)

(T_NONE, T_A_CONST, T_B_CONST, T_A_MEAS, T_A_MEAS_HALF, T_A_MEAS_DBL,
 T_B_MEAS, T_B_MEAS_HALF, T_B_MEAS_DBL, T_CAPTURE, T_CAPTURE_A_CONST,
 T_CAPTURE_B_CONST, T_STOP_A, T_STOP_B, T_A_ADD, T_B_ADD) = range(16)

A_NEVER, A_CNTZ, A_SAMPLE, A_MATCH = range(4)

# host CSR map
CSR_CTRL, CSR_STATUS, CSR_RULE_ADDR, CSR_RULE_LO, CSR_RULE_HI = 0, 1, 2, 3, 4
CSR_CONST_ADDR, CSR_CONST_DATA, CSR_TX_FIFO, CSR_RX_FIFO = 5, 6, 7, 8
CSR_TIMESTAMP, CSR_ERROR, CSR_CHAN_CFG, CSR_MATCH, CSR_ID = 9, 10, 11, 12, 13
CSR_FILTER = 14          # [12:0] glitch filter on, per input pin (in_idx)
# streaming frames: first byte, then 10-TCK slots {valid, last, byte} while TMS is low
STREAM_TX, STREAM_RX, STREAM_DX = 0x8F, 0x0F, 0x90
STREAM_SLOT = 10
# serial lane (docs/lane.md)
CSR_LANE_CFG, CSR_LANE_BIT, CSR_CRC_POLY, CSR_CRC_INIT = 17, 18, 19, 20
CSR_CRC_RESIDUE, CSR_LANE_SYNC, CSR_CRC_VALUE = 21, 22, 23
# frame buffer: 2 KB beside the lane (src/reflex_frame.sv)
CSR_FBUF_ADDR, CSR_FBUF_DATA, CSR_FBUF_TX, CSR_FBUF_RX, CSR_FBUF_RXCNT = 24, 25, 26, 27, 28
# subroutines: START [5:0] state that init starts from; read: [13:8] the link register
CSR_START = 29
# pass-through: route r in [16r+8:16r] = {enable, dst channel[3:0], src pin[3:0]}
CSR_PASS = 30
# VERSION (read only): [7:0] revision, [31:8] one bit per feature (FEAT_*)
CSR_VERSION = 31
# TIMER_SCALE: [3:0] timer A, [7:4] timer B, [11:8] measure: shift 0..15.
# A timer loaded from a constant counts const << shift cycles; the measured
# interval is cycles >> shift (saturated at 0xFFFF).
CSR_TIMER_SCALE = 32
# PIN_INV: [12:0] pin inputs inverted, [28:16] push-pull outputs inverted
CSR_PIN_INV = 33
FEAT_LANE, FEAT_FBUF, FEAT_PASS, FEAT_FILTER = 1 << 8, 1 << 9, 1 << 10, 1 << 11
FEAT_CALL, FEAT_TSCALE, FEAT_PIN_INV = 1 << 12, 1 << 13, 1 << 14
FEAT_BMC = 1 << 15
FEAT_HDLC, FEAT_PARITY = 1 << 16, 1 << 17   # HDLC flags on lane RX; parity bit
VERSION_REV = 2
VERSION_VALUE = (VERSION_REV | FEAT_LANE | FEAT_FBUF | FEAT_PASS | FEAT_FILTER
                 | FEAT_CALL | FEAT_TSCALE | FEAT_PIN_INV | FEAT_BMC | FEAT_HDLC
                 | FEAT_PARITY)
MAX_SHIFT = 15
MAX_TIMER = 0xFFFF << MAX_SHIFT   # longest timer load, in cycles
RET_STATE = 63          # next = 63 with the link bit: return
FBUF_SIZE = 2048
FBUF_LEN_SHIFT = 11      # FBUF_TX: [10:0] base, [22:11] length
FBUF_LANE = 1 << 31      # FBUF_TX / FBUF_RX: the lane uses the buffer instead of the FIFO
M_NONE, M_PTR, M_LOAD, M_STORE = range(4)
L_NONE, L_TX, L_TX_CRC, L_ABORT, L_RX, L_RX_STOP, L_CRC_RESET = range(7)
LC_NRZ, LC_NRZI, LC_MAN, LC_BMC = 0, 1, 2, 3     # line codes (BMC: biphase mark)
LS_NONE, LS_ONES, LS_EQUAL, LS_FLAGS = 0, 1, 2, 3   # stuffing (3: ones, HDLC flags on RX)
LE_NONE, LE_USB, LE_HOLD = 0, 1, 2             # end patterns
FIFO_LAST = 1 << 8       # TX_FIFO write: tag the byte as the end of a message
RX_VALID, RX_LAST = 1 << 8, 1 << 9   # RX_FIFO read

CTRL_RUN, CTRL_INIT, CTRL_STEP, CTRL_GO, CTRL_SRST = 1, 2, 4, 8, 16

ERR_RULE, ERR_OVERRUN, ERR_TX_OVF, ERR_TX_UNF, ERR_RX_OVF = 1, 2, 4, 8, 16
ERR_ALL = 0x1F
EVT_CLEAR = 1 << 8

ID_VALUE = 0x52464C58    # "RFLX"

PH_IDLE, PH_FETCH, PH_READY, PH_EXEC = range(4)


def pack(**kw):
    """Build a 64-bit rule word from named fields."""
    w = 0
    for name, val in kw.items():
        lsb, width = FIELDS[name]
        if not 0 <= val < (1 << width):
            raise ValueError(f"field {name}={val} does not fit {width} bits")
        w |= val << lsb
    return w


def unpack(word):
    return {n: (word >> lsb) & ((1 << w) - 1) for n, (lsb, w) in FIELDS.items()}


def cfg_word(od, init_oe, init_val, msb_first):
    return (od & 0xFF) | ((init_oe & 0xFF) << 8) | ((init_val & 0x1FFF) << 16) | (
        (1 if msb_first else 0) << 31)


def lane_cfg_word(code=0, stuff=0, stuff_n=0, lsb=1, ch_p=0, ch_n=0, p_en=0, n_en=0,
                  rx_pin=0, end=0, crc_width=0, crc_refl=0, crc_inv=0):
    """LANE_CFG register: see docs/lane.md."""
    return ((code & 3) | ((stuff & 3) << 2) | ((stuff_n & 7) << 4) | ((lsb & 1) << 7)
            | ((ch_p & 15) << 8) | ((ch_n & 15) << 12) | ((p_en & 1) << 16)
            | ((n_en & 1) << 17) | ((rx_pin & 15) << 18) | ((end & 3) << 22)
            | ((crc_width & 63) << 24) | ((crc_refl & 1) << 30) | ((crc_inv & 1) << 31))
