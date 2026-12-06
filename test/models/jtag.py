"""An independent JTAG target (IEEE 1149.1 TAP), written from the standard's
state diagram: TMS and TDI are sampled on the rising edge of TCK, TDO changes
on the falling edge (the register's bit 0 while in Shift-IR / Shift-DR).

A 4-bit instruction register (captures 0b0101, reset value IDCODE) and three
data registers: IDCODE (32 bits, read only), BYPASS (1 bit) and USER (32-bit
read/write, updated in Update-DR)."""

from cocotb.triggers import Edge

# TAP states
(RESET, IDLE, SEL_DR, CAP_DR, SH_DR, EX1_DR, PAUSE_DR, EX2_DR, UPD_DR,
 SEL_IR, CAP_IR, SH_IR, EX1_IR, PAUSE_IR, EX2_IR, UPD_IR) = range(16)

NEXT = {  # state: (next with TMS 0, next with TMS 1)
    RESET: (IDLE, RESET),     IDLE: (IDLE, SEL_DR),
    SEL_DR: (CAP_DR, SEL_IR), CAP_DR: (SH_DR, EX1_DR),
    SH_DR: (SH_DR, EX1_DR),   EX1_DR: (PAUSE_DR, UPD_DR),
    PAUSE_DR: (PAUSE_DR, EX2_DR), EX2_DR: (SH_DR, UPD_DR),
    UPD_DR: (IDLE, SEL_DR),   SEL_IR: (CAP_IR, RESET),
    CAP_IR: (SH_IR, EX1_IR),  SH_IR: (SH_IR, EX1_IR),
    EX1_IR: (PAUSE_IR, UPD_IR), PAUSE_IR: (PAUSE_IR, EX2_IR),
    EX2_IR: (SH_IR, UPD_IR),  UPD_IR: (IDLE, SEL_DR),
}

IR_LEN, IR_CAPTURE = 4, 0b0101
I_USER, I_IDCODE, I_BYPASS = 0x8, 0xE, 0xF
IDCODE = 0x1234_5677           # bit 0 is 1, as the standard requires
HOLD_NS = 100                  # TMS/TDI hold after the rising edge of TCK


class JtagTargetModel:
    """get(name) gives the level of 'tck', 'tms', 'tdi'; set_tdo(v) drives TDO."""

    def __init__(self, sig, get, set_tdo):
        self.sig, self.get, self.set_tdo = sig, get, set_tdo
        self.state = RESET
        self.ir = I_IDCODE
        self.user = 0
        self.sr, self.sr_len = 0, 1
        self.visited = []                  # every state entered, in order
        self.setup_ns = []                 # TMS/TDI setup before each TCK rise
        self.hold_ns = []                  # TCK rise to the next TMS/TDI change
        self.violations = []

    def _dr(self):
        if self.ir == I_IDCODE:
            return IDCODE, 32
        if self.ir == I_USER:
            return self.user, 32
        return 0, 1                        # BYPASS and anything unknown

    def _rise(self, tms, tdi):
        s = self.state
        if s == CAP_IR:
            self.sr, self.sr_len = IR_CAPTURE, IR_LEN
        elif s == CAP_DR:
            self.sr, self.sr_len = self._dr()
        elif s in (SH_IR, SH_DR):
            self.sr = (self.sr >> 1) | (tdi << (self.sr_len - 1))
        self.state = NEXT[s][tms]
        if self.state == RESET:
            self.ir = I_IDCODE
        self.visited.append(self.state)

    def _fall(self):
        s = self.state
        if s == UPD_IR:
            self.ir = self.sr & ((1 << IR_LEN) - 1)
        elif s == UPD_DR and self.ir == I_USER:
            self.user = self.sr
        self.set_tdo(self.sr & 1 if s in (SH_IR, SH_DR) else 1)

    async def run(self):
        from cocotb.utils import get_sim_time
        tck, tms, tdi = self.get("tck"), self.get("tms"), self.get("tdi")
        changed = get_sim_time("ns")
        rose = changed - 1_000_000             # no rising edge seen yet
        self.set_tdo(1)
        while True:
            await Edge(self.sig)
            now = get_sim_time("ns")
            n_tck, n_tms, n_tdi = self.get("tck"), self.get("tms"), self.get("tdi")
            if (n_tms, n_tdi) != (tms, tdi):
                # sampled on the rising edge: they must hold after it. A change
                # with the falling edge is normal.
                if now - rose < HOLD_NS:
                    self.violations.append(f"TMS/TDI changed {now - rose} ns after TCK rose, at {now} ns")
                self.hold_ns.append(now - rose)
                changed = now
            if tck == 0 and n_tck == 1:
                rose = now
                self.setup_ns.append(now - changed)
                self._rise(n_tms, n_tdi)
            elif tck == 1 and n_tck == 0:
                self._fall()
            tck, tms, tdi = n_tck, n_tms, n_tdi
