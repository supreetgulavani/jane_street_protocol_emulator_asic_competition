"""Cycle-accurate reference model of the REFLEX engine.

It runs the encoded rule words, not the .rfx source: the model and the RTL
decode the same words independently, and the tests compare them every cycle.

Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
Last change: 12/21/2026
"""

from . import isa as I

M16 = 0xFFFF
M32 = 0xFFFFFFFF
M31 = (1 << 31) - 1
M40 = (1 << 40) - 1


class _Next:
    """Next-state values for one clock edge. A value not assigned yet reads
    as the current state, so each block only names what it changes."""
    def __init__(self, cur):
        object.__setattr__(self, "_cur", cur)

    def __getattr__(self, k):            # only called for names not yet set
        return getattr(object.__getattribute__(self, "_cur"), k)


class _Wires:
    """This cycle's combinational signals, passed between the blocks."""


class Model:
    def __init__(self):
        self.mem = [0] * I.N_RULES
        self.reset()

    # reset
    def reset(self):
        # host loader (pins: bit0 TCK, bit1 TMS, bit2 TDI)
        self.h_s1 = 0b010
        self.h_s2 = 0b010
        self.tck_p = 0
        self.bitcnt = 0
        self.shin = 0
        self.sh_q = 0
        self.tdo_sr = 0
        self.go_q = 0
        self.rb_q = 0
        self.wpend = self.rpend = 0
        self.paddr = 0
        # CSRs
        self.run = 0
        self.rule_addr = 0
        self.rule_lo = 0
        self.rule_hi = 0
        self.const_addr = 0
        self.od = 0
        self.filt_en = 0       # FILTER register: glitch filter per input pin
        self.lane = Lane()     # serial lane (src/reflex_lane.sv)
        self.frame = Frame()   # frame buffer (src/reflex_frame.sv)
        self.lane_cfg = self.lane_period = self.lane_sync = 0
        self.crc_poly = self.crc_init = self.crc_residue = 0
        self.init_oe = 0
        self.init_val = 0
        self.msb_first = 0
        self.match = 0
        self.mask = 0
        self.start = 0         # START: the state init starts from
        self.link = 0          # the return state of a call
        self.pass_cfg = 0      # PASS: two pin-to-pin routes
        self.tscale = 0        # TIMER_SCALE: {measure, B, A} shifts
        self.inv_in = 0        # PIN_INV: inputs inverted at the pads
        self.inv_out = 0       # PIN_INV: push-pull outputs inverted at the pads
        self.err = 0
        self.evt = 0
        self.const = [0] * I.N_CONST
        self.mem_dout = 0
        # io
        self.s1 = 0
        self.s2 = 0
        self.prev = 0
        self.h2 = 0            # glitch filter history: s2 delayed 2 and 3
        self.h3 = 0
        self.fv = 0            # filtered level: changes after 4 equal samples
        self.fq = 0            # fv one cycle ago
        self.lvl = 0           # level the matcher sees (filtered where enabled)
        self.pend = 0          # bits 0..12 rise, 13..25 fall, 26 tA, 27 tB, 28 go
        self.out_val = 0
        self.out_oe = 0
        # sequencer
        self.state = 0
        self.phase = I.PH_IDLE
        self.fcnt = 0
        self.cache = [0, 0, 0, 0]
        self.act = 0
        self.snap = 0
        self.stepping = 0
        # timers
        self.tA = 0
        self.tB = 0
        self.runA = 0
        self.runB = 0
        self.lateA = self.lateB = 255
        self.now = 0           # 31-bit cycle counter (TIMESTAMP shows [15:0])
        self.stamp = 0
        self.meas = 0
        # data
        self.sr = 0
        self.cnt = 0
        self.tx = []           # entries {last, byte}: bit 8 tags the end of a message
        self.rx = []
        self.last_q = 0        # the byte last loaded from the TX FIFO was tagged last
        self.par = 0           # parity of the bits shifted since the last counter load
        # streaming host frames
        self.st_tx = self.st_rx = 0
        self.st_n = 0
        self.ld_next = self.skip = self.pres_v = 0
        # bookkeeping for tests (not architectural state)
        self.fired = None      # (state, rule) matched in the last step, or None
        self.fired_word = None # the rule word that matched, or None
        self.n_hits = 0        # how many of the state's rules matched in the last step
        self.executed = None   # (word, state, next, alt taken, sample) of an EXEC this step

    # outputs
    @property
    def uo_out(self):
        tdo = ((len(self.tx) == I.FIFO_DEPTH) if (self.st_tx and not self.st_rx)
               else (self.tdo_sr >> 31) & 1)
        val = self._pads()[0] ^ self.inv_out
        return int(tdo) | (self.evt << 1) | (
            (1 if self.err else 0) << 2) | (((val >> 8) & 0x1F) << 3)

    def _pads(self):
        # pass-through routes (synchronized pin XOR the channel's output flop),
        # then the lane on its channels while it transmits
        val, oe = self.out_val, self.out_oe
        fe = self.filt_en
        lvl = ((self.s2 & ~fe) | (self.fv & fe)) & 0x1FFF   # pin_sync after this edge
        routes = [((self.pass_cfg >> (16 * r)) & 0x1FF) for r in (1, 0)]  # route 0 wins
        for rt in routes:
            src, dst, en = rt & 15, (rt >> 4) & 15, (rt >> 8) & 1
            if not en or dst > 12:
                continue
            pl = (lvl >> src) & 1 if src < 13 else 0
            pv = pl ^ ((self.out_val >> dst) & 1)
            val = (val & ~(1 << dst)) | (pv << dst)
            if dst < 8:
                o = (1 - pv) if (self.od >> dst) & 1 else 1
                oe = (oe & ~(1 << dst)) | (o << dst)
        return self.lane.pads(self.lane_cfg, self.od, val, oe)

    @property
    def uio_out(self):
        return (self._pads()[0] ^ self.inv_out) & 0xFF & ~self.od

    @property
    def uio_oe(self):
        return self._pads()[1]

    # CSRs
    def _status(self):
        return (self.state | (self.phase << 6) | (self.run << 8)
                | ((len(self.tx) == 0) << 9) | ((len(self.tx) == I.FIFO_DEPTH) << 10)
                | ((len(self.rx) == 0) << 11) | ((len(self.rx) == I.FIFO_DEPTH) << 12)
                | (self.evt << 13) | ((1 if self.err else 0) << 14)
                | (self.cnt << 16) | (self.sr << 24))

    def _csr_read(self, addr):
        if addr == I.CSR_CTRL:
            return self.run
        if addr == I.CSR_STATUS:
            return self._status()
        if addr == I.CSR_RULE_ADDR:
            return self.rule_addr
        if addr == I.CSR_RULE_LO:
            return self.rule_lo
        if addr == I.CSR_RULE_HI:
            return self.rule_hi
        if addr == I.CSR_CONST_ADDR:
            return self.const_addr
        if addr == I.CSR_CONST_DATA:
            return self.const[self.const_addr]
        if addr == I.CSR_RX_FIFO:
            if not self.rx:
                return 0
            e = self.rx[0]
            return (e & 0xFF) | I.RX_VALID | (I.RX_LAST if e & 0x100 else 0)
        if addr == I.CSR_TIMESTAMP:
            return ((self.now & M16) << 16) | self.meas
        if addr == I.CSR_ERROR:
            return self.err | (self.evt << 8)
        if addr == I.CSR_CHAN_CFG:
            return I.cfg_word(self.od, self.init_oe, self.init_val, self.msb_first)
        if addr == I.CSR_MATCH:
            return self.match | (self.mask << 8)
        if addr == I.CSR_FILTER:
            return self.filt_en
        if addr == I.CSR_START:
            return self.start | (self.link << 8)
        if addr == I.CSR_PASS:
            return self.pass_cfg
        if addr == I.CSR_VERSION:
            return I.VERSION_VALUE
        if addr == I.CSR_TIMER_SCALE:
            return self.tscale
        if addr == I.CSR_PIN_INV:
            return self.inv_in | (self.inv_out << 16)
        regs = {I.CSR_LANE_CFG: self.lane_cfg, I.CSR_LANE_BIT: self.lane_period,
                I.CSR_CRC_POLY: self.crc_poly, I.CSR_CRC_INIT: self.crc_init,
                I.CSR_CRC_RESIDUE: self.crc_residue, I.CSR_LANE_SYNC: self.lane_sync,
                I.CSR_CRC_VALUE: self.lane.rcrc, I.CSR_FBUF_ADDR: self.frame.hptr,
                I.CSR_FBUF_DATA: self.frame.hdata, I.CSR_FBUF_TX: self.frame.tx_cfg,
                I.CSR_FBUF_RX: self.frame.rx_cfg, I.CSR_FBUF_RXCNT: self.frame.rx_cnt}
        if addr in regs:
            return regs[addr]
        if addr == I.CSR_ID:
            return I.ID_VALUE
        return 0

    # step: one clock edge. Each block below mirrors one RTL module and runs
    # in the order the original single function did. Reads of `n` (next
    # values) fall back to the current state until a block assigns them;
    # `x` holds this cycle's combinational signals.
    def step(self, ui_in, uio_in):
        n, x = _Next(self), _Wires()
        self.executed = None
        x.pins_in = ((uio_in & 0xFF) | (((ui_in >> 3) & 0x1F) << 8)) ^ self.inv_in
        x.host_in = ui_in & 7
        self._host(n, x)
        self._rule_port(n, x)
        self._engine(n, x)
        self._sequencer(n, x)
        self._latches(n, x)
        self._timers(n, x)
        self._fifos(n, x)
        self._frame_buffer(n, x)
        self._csr_write(n, x)
        self._commit(n, x)

    # host link (src/reflex_host.sv), from the current registers
    def _host(self, n, x):
        s = self
        tck = s.h_s2 & 1
        sel = ((s.h_s2 >> 1) & 1) == 0
        tdi = (s.h_s2 >> 2) & 1
        x.tck = tck
        tck_rise = tck and not s.tck_p
        tck_fall = (not tck) and s.tck_p
        cmd_b = bool(s.sh_q and s.bitcnt == 8)
        cmd = s.shin & 0xFF
        streaming = bool(s.st_tx or s.st_rx)
        slot_end = bool(s.sh_q and streaming and s.st_n == 9)
        x.st_push = bool(slot_end and s.st_tx and (s.shin >> 9) & 1)
        x.st_pop = bool(slot_end and s.st_rx and s.pres_v)
        x.csr_re = cmd_b and ((s.shin >> 7) & 1) == 0
        x.csr_we = (s.sh_q and s.bitcnt == 40 and ((s.shin >> 39) & 1) == 1
                    and not streaming)
        rx_word = (0x200 | (s.rx[0] & 0x1FF)) if s.rx else 0   # {valid, last, byte}
        if not sel:
            n.st_tx = n.st_rx = n.st_n = 0
        elif cmd_b:
            n.st_tx = 1 if cmd in (I.STREAM_TX, I.STREAM_DX) else 0
            n.st_rx = 1 if cmd in (I.STREAM_RX, I.STREAM_DX) else 0
            n.st_n = 0
        elif s.sh_q and streaming:
            n.st_n = 0 if s.st_n == 9 else s.st_n + 1
        n.ld_next = 1 if (slot_end and s.st_rx) else 0
        x.raddr = s.shin & 0x7F
        x.waddr = (s.shin >> 32) & 0x7F
        x.wdata = s.shin & M32

        if not sel:
            n.bitcnt = 0
        elif tck_rise:
            n.shin = ((s.shin << 1) | tdi) & M40
            n.bitcnt = min(s.bitcnt + 1, 63)
        n.sh_q = 1 if (sel and tck_rise) else 0
        if cmd_b and cmd in (I.STREAM_RX, I.STREAM_DX):
            n.tdo_sr = rx_word << 22
            n.pres_v = rx_word >> 9
        elif s.ld_next:
            n.tdo_sr = rx_word << 22
            n.pres_v = rx_word >> 9
            n.skip = 1
        elif x.csr_re:
            n.tdo_sr = s._csr_read(x.raddr)
        elif sel and tck_fall and s.bitcnt >= 9:
            if s.skip:
                n.skip = 0
            else:
                n.tdo_sr = (s.tdo_sr << 1) & M32

        x.w = w = (lambda a: x.csr_we and x.waddr == a)
        wdata = x.wdata
        x.init = bool(w(I.CSR_CTRL) and (wdata & I.CTRL_INIT))
        x.step_p = bool(w(I.CSR_CTRL) and (wdata & I.CTRL_STEP))
        x.srst = bool(w(I.CSR_CTRL) and (wdata & I.CTRL_SRST))
        n.go_q = 1 if (w(I.CSR_CTRL) and (wdata & I.CTRL_GO)) else 0

    # rule memory port (src/reflex_mem.sv): the fetch first, then the host
    def _rule_port(self, n, x):
        s, w, wdata = self, x.w, x.wdata
        n.rb_q = 0
        x.mem_write = None
        want_w = bool(w(I.CSR_RULE_HI))
        want_r = bool(w(I.CSR_RULE_ADDR) and (wdata >> 31) & 1)
        busy = s.phase == I.PH_FETCH and s.fcnt <= 3
        haddr = s.paddr if (s.wpend or s.rpend) else (s.rule_addr if want_w else wdata & 0xFF)
        n.wpend = 1 if (want_w or s.wpend) and busy else 0
        n.rpend = 1 if (want_r or s.rpend) and busy else 0
        n.paddr = s.rule_addr if want_w else (wdata & 0xFF if want_r else s.paddr)
        if busy:
            n.mem_dout = s.mem[(s.state << 2) | (s.fcnt & 3)]
        elif want_w or s.wpend:
            x.mem_write = (haddr, (wdata << 32) | s.rule_lo)
        elif want_r or s.rpend:
            n.mem_dout = s.mem[haddr]
            n.rb_q = 1

    # engine: input levels and edges, the lane, events and the rule match
    def _engine(self, n, x):
        s = self
        fe = s.filt_en
        lvl = ((s.s2 & ~fe) | (s.fv & fe)) & 0x1FFF
        lvl_prev = ((s.prev & ~fe) | (s.fq & fe)) & 0x1FFF
        s.lvl = x.lvl = lvl
        rise = lvl & ~lvl_prev & 0x1FFF
        fall = ~lvl & lvl_prev & 0x1FFF
        x.active = active = bool((s.run or s.stepping) and s.phase != I.PH_IDLE)
        evA = 1 if (active and s.runA and s.tA <= 2) else 0
        evB = 1 if (active and s.runB and s.tB <= 2) else 0

        # serial lane, fed from the TX FIFO or the frame buffer
        a_exec, a_lane, a_mem = s.phase == I.PH_EXEC, (s.act >> 52) & 7, (s.act >> 55) & 3
        f_go = s.frame.go(a_exec, a_lane)
        f_slot_tx = a_exec and a_mem == I.M_PTR and a_lane in (I.L_TX, I.L_TX_CRC)
        ln_exec = (a_exec and not f_slot_tx) or f_go
        ln_op = (I.L_TX_CRC if s.frame.go_crc else I.L_TX) if f_go else a_lane
        fb_tx, fb_rx = s.frame.tx_buf(a_exec, a_mem, a_lane), s.frame.rx_buf()
        ln_pop, ln_push, x.ln_byte, ln_ev = s.lane.step(
            s.lane_cfg, s.lane_period, s.crc_poly, s.crc_init, s.crc_residue, s.lane_sync,
            ln_exec, ln_op, x.init,
            *((s.frame.b_empty(), s.frame.b_head()) if fb_tx
              else (len(s.tx) == 0, s.tx[0] if s.tx else 0)), lvl)
        x.b_pop, x.b_push = (ln_pop if fb_tx else 0), (ln_push if fb_rx else 0)
        x.ln_pop = 0 if fb_tx else ln_pop
        x.ln_push = 0 if fb_rx else ln_push

        lane_live = ln_ev[0] | (ln_ev[1] << 1) | (ln_ev[2] << 2) | (ln_ev[3] << 3)
        x.live = live = (rise | (fall << 13) | (evA << 26) | (evB << 27) | (s.go_q << 28)
                         | (lane_live << 29))
        seen = live | s.pend
        x.armed = armed = active and s.phase == I.PH_READY

        cntz = 1 if s.cnt == 0 else 0
        mtch = 1 if ((s.sr ^ s.match) & s.mask) == 0 else 0
        txne = 1 if s.tx else 0
        qv = lvl | (cntz << 13) | (mtch << 14) | (txne << 15)

        hits = [i for i in range(4)
                if armed and s._match(s.cache[i], seen, qv, cntz, mtch, txne)]
        x.fire = bool(hits)
        x.sel_rule = hits[0] if hits else 0
        keep = 0
        for i in hits[1:]:
            keep |= s._event(s.cache[i])
        if hits:
            keep &= ~s._event(s.cache[x.sel_rule])
        x.keep = keep
        s.fired = (s.state, x.sel_rule) if x.fire else None
        s.fired_word = s.cache[x.sel_rule] if x.fire else None
        s.n_hits = len(hits)

    # sequencer (src/reflex_seq.sv): FETCH 4 words, READY, EXEC
    def _sequencer(self, n, x):
        s = self
        n.stepping = 1 if x.step_p else s.stepping
        x.loadA = x.loadB = None
        x.stopA = x.stopB = False
        x.tx_pop = False
        x.rx_push = None
        if s.phase == I.PH_FETCH:
            if s.fcnt >= 1:
                n.cache = list(s.cache)
                n.cache[s.fcnt - 1] = s.mem_dout
            if s.fcnt == 4:
                n.phase = I.PH_READY
            n.fcnt = s.fcnt + 1
        elif s.phase == I.PH_READY:
            if x.fire:
                n.act = s.cache[x.sel_rule]
                n.snap = x.lvl
                n.phase = I.PH_EXEC
        elif s.phase == I.PH_EXEC:
            f = I.unpack(s.act)
            nxt = s._exec_data(n, x, f)
            s._exec_pins(n, x, f)
            s._exec_timer(n, x, f)
            n.state = nxt
            s.executed = (s.act, s.state, nxt, x.alt, x.smp)
            if nxt != s.state:
                n.phase = I.PH_FETCH
                n.fcnt = 0
            else:
                n.phase = I.PH_READY

    # EXEC: sample, data op, counter, alternate next state, flags
    def _exec_data(self, n, x, f):
        s = self
        x.outbit_pre = (s.sr >> 7) & 1 if s.msb_first else s.sr & 1
        ss = f["smp_src"]
        if ss < I.N_PINS:
            smp = (s.snap >> ss) & 1
        elif ss == I.SMP_ONE:
            smp = 1
        elif ss == I.SMP_DATA:
            smp = x.outbit_pre
        else:
            smp = 0
        x.smp = smp
        x.cval = cval = s.const[f["const_idx"]]

        d = f["data_op"]
        if d == I.D_SHIFT:
            if s.msb_first:
                n.sr = ((s.sr << 1) | smp) & 0xFF
            else:
                n.sr = (s.sr >> 1) | (smp << 7)
        elif d == I.D_LOAD_TX:
            if s.tx:
                n.sr = s.tx[0] & 0xFF
                n.last_q = (s.tx[0] >> 8) & 1
                x.tx_pop = True
            else:
                n.sr = 0xFF
                n.last_q = 0
                n.err |= I.ERR_TX_UNF
        elif d == I.D_STORE_RX:
            x.rx_push = s.sr
        elif d == I.D_STORE_RX_LAST:
            x.rx_push = s.sr | 0x100
        elif d == I.D_XCHG:
            x.rx_push = s.sr
            if s.tx:
                n.sr = s.tx[0] & 0xFF
                n.last_q = (s.tx[0] >> 8) & 1
                x.tx_pop = True
            else:
                n.sr = 0xFF
                n.last_q = 0
        elif d == I.D_LOAD_CONST:
            n.sr = cval & 0xFF
        elif d == I.D_LOAD_MEAS:
            n.sr = s.meas & 0xFF
        x.outbit_post = (n.sr >> 7) & 1 if s.msb_first else n.sr & 1

        c = f["cnt_op"]
        if c == I.C_DEC:
            n.cnt = s.cnt - 1 if s.cnt else 0
        elif c == I.C_LOAD8:
            n.cnt = 8
        elif c == I.C_LOAD_CONST:
            n.cnt = cval & 0xFF

        # parity: a counter load clears it, then a shift toggles it on a 1:
        # the pin bit shifted in, or (a constant shifted in) the bit shifted out
        par = 0 if c in (I.C_LOAD8, I.C_LOAD_CONST) else s.par
        if d == I.D_SHIFT:
            par ^= smp if ss < I.N_PINS else x.outbit_pre
        n.par = par

        ac = f["alt_cond"]
        if ac == I.A_CNTZ:
            alt = n.cnt == 0
        elif ac == I.A_SAMPLE:
            alt = smp == 1
        elif ac == I.A_MATCH:
            alt = ((n.sr ^ s.match) & s.mask) == 0
        else:
            alt = False
        # call: link <- state + 1, go to next; return (next = 63): go to the link
        base = s.link if (f["link"] and f["next"] == I.RET_STATE) else f["next"]
        if f["link"] and f["next"] != I.RET_STATE:
            n.link = (s.state + 1) & 63

        if alt or not f["f_alt_only"]:
            if f["f_event"]:
                n.evt = 1
            if f["f_error"]:
                n.err |= I.ERR_RULE
            if f["f_halt"]:
                n.run = 0
        n.stepping = 1 if x.step_p else 0
        x.alt = bool(alt)
        return (base | 1) if alt else base

    # EXEC: the two pin actions (src/reflex_io.sv)
    def _exec_pins(self, n, x, f):
        s = self
        bits = {I.P_LOW: 0, I.P_HIGH: 1, I.P_DATA: x.outbit_pre,
                I.P_NEXT: x.outbit_post, I.P_SAMPLE: x.smp}
        p2_valid = f["p2_op"] != I.P_NONE
        for k, (ch, op) in enumerate(((f["p1_ch"], f["p1_op"]),
                                      (f["p2_ch"], f["p2_op"]))):
            if op == I.P_NONE or ch >= I.N_PINS:
                continue
            if k == 0 and p2_valid and ch == f["p2_ch"]:
                continue   # same channel named twice: action 2 wins
            m = 1 << ch
            if ch < 8 and (s.od & m):
                if op == I.P_RELEASE:
                    n.out_oe &= ~m
                elif op == I.P_TOGGLE:
                    n.out_oe ^= m
                else:
                    n.out_oe = (n.out_oe & ~m) | ((bits[op] ^ 1) << ch)
            else:
                if op == I.P_RELEASE:
                    if ch < 8:
                        n.out_oe &= ~m
                elif op == I.P_TOGGLE:
                    n.out_val ^= m
                    if ch < 8:
                        n.out_oe |= m
                else:
                    n.out_val = (n.out_val & ~m) | (bits[op] << ch)
                    if ch < 8:
                        n.out_oe |= m

    # EXEC: the timer op and capture (src/reflex_timer.sv). Timers count
    # cycles: a constant is shifted by its timer's scale, a measure by the
    # measure scale.
    def _exec_timer(self, n, x, f):
        s = self
        sh_a, sh_b, sh_m = s.tscale & 15, (s.tscale >> 4) & 15, (s.tscale >> 8) & 15
        cyc_a, cyc_b = x.cval << sh_a, x.cval << sh_b
        m_cyc, m_half, m_dbl = s.meas << sh_m, (s.meas >> 1) << sh_m, min(s.meas << 1, M16) << sh_m
        t = f["tmr_op"]
        if t in (I.T_A_CONST, I.T_CAPTURE_A_CONST):
            x.loadA = cyc_a
        elif t == I.T_A_MEAS:
            x.loadA = m_cyc
        elif t == I.T_A_MEAS_HALF:
            x.loadA = m_half
        elif t == I.T_A_MEAS_DBL:
            x.loadA = m_dbl
        elif t in (I.T_B_CONST, I.T_CAPTURE_B_CONST):
            x.loadB = cyc_b
        elif t == I.T_B_MEAS:
            x.loadB = m_cyc
        elif t == I.T_B_MEAS_HALF:
            x.loadB = m_half
        elif t == I.T_B_MEAS_DBL:
            x.loadB = m_dbl
        elif t in (I.T_A_ADD, I.T_B_ADD):
            isA = t == I.T_A_ADD
            run, cnt, late, cyc = ((s.runA, s.tA, s.lateA, cyc_a) if isA
                                   else (s.runB, s.tB, s.lateB, cyc_b))
            if run:
                v = (cnt - 1 + cyc) & M31
            elif late == 255:
                v = cyc
            elif cyc <= late + 1:
                v = 2
                n.err |= I.ERR_OVERRUN
            else:
                v = (cyc - late) & M31
            if isA:
                x.loadA = v
            else:
                x.loadB = v
        elif t == I.T_STOP_A:
            x.stopA = True
        elif t == I.T_STOP_B:
            x.stopB = True
        if t in (I.T_CAPTURE, I.T_CAPTURE_A_CONST, I.T_CAPTURE_B_CONST):
            n.meas = min(((s.now - s.stamp) & M31) >> sh_m, M16)
            n.stamp = s.now

    # sticky event latches: an event waits until a rule can see it
    def _latches(self, n, x):
        s = self
        if x.active and (s.pend & x.live):
            n.err |= I.ERR_OVERRUN
        if not x.active:
            n.pend = s.pend
        elif x.armed:
            n.pend = x.keep
        else:
            n.pend = s.pend | x.live
        if x.loadA is not None or x.stopA:
            n.pend &= ~(1 << 26)
        if x.loadB is not None or x.stopB:
            n.pend &= ~(1 << 27)

    # timers A and B (src/reflex_timer.sv)
    def _timers(self, n, x):
        s = self
        if x.active:
            n.lateA = 0 if (s.runA and s.tA <= 2) else min(255, s.lateA + 1)
            n.lateB = 0 if (s.runB and s.tB <= 2) else min(255, s.lateB + 1)
        if x.loadA is not None:
            n.tA, n.runA = x.loadA, 1
        elif x.stopA:
            n.runA = 0
        elif s.runA and x.active:
            if s.tA <= 2:
                n.runA = 0
            else:
                n.tA = s.tA - 1
        if x.loadB is not None:
            n.tB, n.runB = x.loadB, 1
        elif x.stopB:
            n.runB = 0
        elif s.runB and x.active:
            if s.tB <= 2:
                n.runB = 0
            else:
                n.tB = s.tB - 1

    # TX and RX FIFOs (src/reflex_data.sv)
    def _fifos(self, n, x):
        s = self
        tx_push = x.w(I.CSR_TX_FIFO) or x.st_push
        tx_data = (s.shin & 0x1FF) if x.st_push else (x.wdata & 0x1FF)
        rx_pop = (x.csr_re and x.raddr == I.CSR_RX_FIFO) or x.st_pop
        tx_pop = x.tx_pop or x.ln_pop        # the lane and a rule never pop twice
        rx_push = x.ln_byte if x.ln_push else x.rx_push   # the lane has priority
        if tx_push or tx_pop:
            n.tx = list(s.tx)
            if tx_pop:
                n.tx.pop(0)
            if tx_push:
                if len(s.tx) < I.FIFO_DEPTH:
                    n.tx.append(tx_data)
                else:
                    n.err |= I.ERR_TX_OVF
        if rx_push is not None or rx_pop:
            n.rx = list(s.rx)
            if rx_pop and s.rx:
                n.rx.pop(0)
            if rx_push is not None:
                if len(s.rx) < I.FIFO_DEPTH:
                    n.rx.append(rx_push)
                else:
                    n.err |= I.ERR_RX_OVF

    # frame buffer (src/reflex_frame.sv): rule ops, lane, host
    def _frame_buffer(self, n, x):
        s, w = self, x.w
        fa = I.unpack(s.act)
        s.frame.step(w(I.CSR_FBUF_ADDR), w(I.CSR_FBUF_DATA),
                     x.csr_re and x.raddr == I.CSR_FBUF_DATA, w(I.CSR_FBUF_TX),
                     w(I.CSR_FBUF_RX), x.wdata, s.phase == I.PH_EXEC, fa["mem_op"],
                     fa["lane_op"], s.const[fa["const_idx"]], n.sr, x.b_pop, x.b_push,
                     x.ln_byte, x.init)
        if s.frame.sr_load():
            n.sr = s.frame.m_dout            # the byte a load_mem read last cycle

    # CSR writes, which override the engine; then soft reset and init
    def _csr_write(self, n, x):
        s, wdata = self, x.wdata
        if s.rb_q:
            n.rule_lo = s.mem_dout & M32
            n.rule_hi = (s.mem_dout >> 32) & M32
        if x.csr_we:
            a = x.waddr
            if a == I.CSR_CTRL:
                n.run = wdata & 1
            elif a == I.CSR_RULE_ADDR:
                n.rule_addr = wdata & 0xFF
            elif a == I.CSR_RULE_LO:
                n.rule_lo = wdata
            elif a == I.CSR_RULE_HI:
                n.rule_hi = wdata
                n.rule_addr = (s.rule_addr + 1) & 0xFF
            elif a == I.CSR_CONST_ADDR:
                n.const_addr = wdata & 0xF
            elif a == I.CSR_CONST_DATA:
                s.const = list(s.const)
                s.const[s.const_addr] = wdata & M16
                n.const_addr = (s.const_addr + 1) & 0xF
            elif a == I.CSR_ERROR:
                n.err &= ~(wdata & I.ERR_ALL)
                if wdata & I.EVT_CLEAR:
                    n.evt = 0
            elif a == I.CSR_CHAN_CFG:
                s.od = wdata & 0xFF
                s.init_oe = (wdata >> 8) & 0xFF
                s.init_val = (wdata >> 16) & 0x1FFF
                s.msb_first = (wdata >> 31) & 1
            elif a == I.CSR_MATCH:
                s.match = wdata & 0xFF
                s.mask = (wdata >> 8) & 0xFF
            elif a == I.CSR_FILTER:
                s.filt_en = wdata & 0x1FFF
            elif a == I.CSR_LANE_CFG:
                s.lane_cfg = wdata
            elif a == I.CSR_LANE_BIT:
                s.lane_period = wdata & 0xFFFF
            elif a == I.CSR_CRC_POLY:
                s.crc_poly = wdata
            elif a == I.CSR_CRC_INIT:
                s.crc_init = wdata
            elif a == I.CSR_CRC_RESIDUE:
                s.crc_residue = wdata
            elif a == I.CSR_LANE_SYNC:
                s.lane_sync = wdata & 0x1FFFFF
            elif a == I.CSR_START:
                s.start = wdata & 0x3F
            elif a == I.CSR_PASS:
                s.pass_cfg = wdata & 0x01FF01FF
            elif a == I.CSR_TIMER_SCALE:
                s.tscale = wdata & 0xFFF
            elif a == I.CSR_PIN_INV:
                s.inv_in = wdata & 0x1FFF
                s.inv_out = (wdata >> 16) & 0x1FFF
        if x.srst:
            n.tx, n.rx = [], []
            n.err, n.evt = 0, 0
        if x.init:
            n.state, n.phase, n.fcnt = s.start, I.PH_FETCH, 0
            n.link = 0
            n.out_val, n.out_oe = s.init_val, s.init_oe
            n.pend = 0
            n.runA = n.runB = 0
            n.lateA = n.lateB = 255
            n.cnt = n.sr = 0
            n.last_q = 0
            n.par = 0
            n.stepping = 1 if x.step_p else 0

    # commit every next value, then the free-running parts
    def _commit(self, n, x):
        s = self
        if x.mem_write is not None:
            s.mem[x.mem_write[0]] = x.mem_write[1]
        for k, v in vars(n).items():
            if k != "_cur":
                setattr(s, k, v)
        s.out_oe &= 0xFF
        s.fcnt &= 7
        s.h_s2, s.h_s1 = s.h_s1, x.host_in
        s.tck_p = x.tck
        ones = s.s2 & s.prev & s.h2 & s.h3          # glitch filter
        zeros = ~(s.s2 | s.prev | s.h2 | s.h3)
        s.fq, s.fv = s.fv, (s.fv | ones) & ~zeros & 0x1FFF
        s.h3, s.h2 = s.h2, s.prev
        s.prev, s.s2, s.s1 = s.s2, s.s1, x.pins_in
        s.lane.commit()
        s.frame.commit()
        s.now = (s.now + 1) & M31

    # event a rule consumes
    def _event(self, word):
        src, evt = word & 0x1F, (word >> 5) & 3
        if evt == 0:
            if src in (I.SRC_TMRA, I.SRC_TMRB):
                return 1 << (26 + src - I.SRC_TMRA)
            if src == I.SRC_GO:
                return 1 << 28
            if I.SRC_PIN0 <= src < I.SRC_PIN0 + I.N_PINS:
                return 1 << (src - I.SRC_PIN0)
            if I.SRC_LANE_DONE <= src <= I.SRC_LANE_ERR:
                return 1 << (29 + src - I.SRC_LANE_DONE)
        elif evt == 1 and I.SRC_PIN0 <= src < I.SRC_PIN0 + I.N_PINS:
            return 1 << (13 + src - I.SRC_PIN0)
        return 0

    # rule match
    def _match(self, word, seen, qv, cntz, mtch, txne):
        src = word & 0x1F
        evt = (word >> 5) & 3
        if src == I.SRC_NEVER:
            return False
        if src == I.SRC_ALWAYS:
            t = True
        elif src in (I.SRC_TMRA, I.SRC_TMRB):
            b = src - I.SRC_TMRA
            run = self.runB if b else self.runA
            t = (bool((seen >> (26 + b)) & 1), False, not run, bool(run))[evt]
        elif src == I.SRC_CNTZ:
            t = (False, False, bool(cntz), not cntz)[evt]
        elif src == I.SRC_GO:
            t = bool((seen >> 28) & 1) if evt == I.EVT_RISE else False
        elif I.SRC_LANE_DONE <= src <= I.SRC_LANE_ERR:
            t = (bool((seen >> (29 + src - I.SRC_LANE_DONE)) & 1), False, False, False)[evt]
        elif src == I.SRC_CRC_OK:
            ok = self.lane.crc_ok(self.lane_cfg, self.crc_residue)
            t = (False, False, bool(ok), not ok)[evt]
        elif src == I.SRC_LANE_BUSY:
            bz = self.lane.busy()
            t = (False, False, bool(bz), not bz)[evt]
        elif src == I.SRC_PARITY:
            t = (False, False, bool(self.par), not self.par)[evt]
        elif src == I.SRC_TXLAST:
            t = (False, False, bool(self.last_q), not self.last_q)[evt]
        elif src == I.SRC_TXNE:
            t = (False, False, bool(txne), not txne)[evt]
        elif src == I.SRC_MATCH:
            t = (False, False, bool(mtch), not mtch)[evt]
        elif I.SRC_PIN0 <= src < I.SRC_PIN0 + I.N_PINS:
            p = src - I.SRC_PIN0
            lvl = (self.lvl >> p) & 1
            t = (bool((seen >> p) & 1), bool((seen >> (13 + p)) & 1),
                 bool(lvl), not lvl)[evt]
        else:
            t = False
        if not t:
            return False
        if (word >> 7) & 1:
            if ((qv >> ((word >> 8) & 0xF)) & 1) != ((word >> 12) & 1):
                return False
        tc = (word >> 13) & 3
        if tc == I.TC_A_ELAPSED and self.runA:
            return False
        if tc == I.TC_B_ELAPSED and self.runB:
            return False
        if tc == I.TC_A_RUNNING and not self.runA:
            return False
        return True


# ---------------------------------------------------------------- serial lane
# A line-for-line port of src/reflex_lane.sv. Each step computes the lane's
# outputs and next state from its current registers (lane_step), and the
# model commits the next state with everything else (lane_commit).
M32 = 0xFFFFFFFF


class Lane:
    TX_REGS = ("tx_on", "crc_app", "half", "cur", "lvl", "se0", "lastb", "spend",
               "sbit", "runb", "ein", "tph", "tcnt", "sh", "nb", "run", "ei",
               "cleft", "tcrc", "tskip", "tfst")
    RX_REGS = ("rx_on", "rwait", "rprev", "rsync", "msync", "mmid", "rrunb", "rcnt",
               "rsh", "hs", "mg", "rnb", "rrun", "rcrc", "rskip",
               "rfst", "rph", "rbc", "rleft", "rpq", "rcok")

    def __init__(self):
        for r in self.TX_REGS + self.RX_REGS:
            setattr(self, r, 0)
        self.lvl = 1
        self.xq = 0
        self.nxt = None

    @staticmethod
    def crc_step(c, d, refl, w5, p, m):
        if refl:
            fb = (c ^ d) & 1
            return ((c >> 1) ^ (p if fb else 0)) & m
        top = (w5 - 1) & 31
        fb = ((c >> top) & 1) ^ d
        return (((c << 1) & M32) ^ (p if fb else 0)) & m

    def step(self, cfg, period, poly, crc_init, residue, sync, exec_, op, init,
             tx_empty, tx_head, pin_lvl):
        """Returns (tx_pop, rx_push, rx_byte, events[4]); stores next state."""
        L = self
        code, smode, sn = cfg & 3, (cfg >> 2) & 3, (cfg >> 4) & 7
        sones = smode in (I.LS_ONES, I.LS_FLAGS)
        hflag = smode == I.LS_FLAGS
        lsb, rxpin, endm = (cfg >> 7) & 1, (cfg >> 18) & 15, (cfg >> 22) & 3
        cw, crefl, cinv = (cfg >> 24) & 63, (cfg >> 30) & 1, (cfg >> 31) & 1
        cw5 = cw & 31
        cmask = M32 if cw >= 32 else (1 << cw) - 1
        fb, chk, canf = (sync >> 16) & 7, (sync >> 19) & 1, (sync >> 20) & 1
        x = (pin_lvl >> rxpin) & 1 if rxpin < 13 else 0
        per1 = 0 if period == 0 else period - 1
        op_tx = exec_ and op in (I.L_TX, I.L_TX_CRC)
        op_abort = exec_ and op == I.L_ABORT
        op_rx = exec_ and op == I.L_RX
        op_rx_stop = exec_ and op == I.L_RX_STOP
        op_crc_reset = exec_ and op == I.L_CRC_RESET

        # ---------------------------------------------------------- TX
        n = {r: getattr(L, r) for r in self.TX_REGS}
        t_done = t_err = tx_pop = 0
        bit_v = have_bit = is_stuff = 0
        elen = 3 if endm == I.LE_USB else 1 if endm == I.LE_NONE else 6
        half_code = code in (I.LC_MAN, I.LC_BMC)
        ei_now = ((L.ei + 1) & 7) if L.ein else 0
        b_spend, b_crc_app, b_runb, b_lvl = L.spend, L.crc_app, L.runb, L.lvl
        b_lastb, b_tph, b_nb, b_run, b_tcrc = L.lastb, L.tph, L.nb, L.run, L.tcrc
        b_tskip = L.tskip
        if op_tx:
            b_spend, b_crc_app, b_runb = 0, 1 if op == I.L_TX_CRC else 0, 0
            b_lvl = 0 if code == I.LC_BMC else 1
            b_lastb, b_tph, b_nb, b_run = 0, 0, 0, 0
            b_tcrc = crc_init & cmask
            b_tskip = (sync >> 9) & 15
            n["tskip"] = b_tskip
            n.update(tx_on=1, crc_app=b_crc_app, ein=0, se0=0, half=0, spend=0, runb=0,
                     run=0, tph=0, nb=0, tcrc=b_tcrc, lvl=1, lastb=0, tfst=1)
        take = op_tx or (L.tx_on and L.tcnt == 0)
        if take and not op_tx and half_code and not L.half and not L.ein:
            n.update(half=1, lvl=(L.lvl ^ L.cur) if code == I.LC_BMC else L.cur, tcnt=per1)
        elif take:
            n.update(half=0, tcnt=per1)
            if b_spend:
                bit_v, have_bit, is_stuff = L.sbit, 1, 1
                n["spend"] = 0
            elif b_tph == 0:
                byte_v = last_v = bits_v = 0
                if b_nb == 0:
                    if tx_empty:
                        n["tx_on"], t_err = 0, 1
                    else:
                        tx_pop = 1
                        byte_v, last_v, bits_v = tx_head & 0xFF, (tx_head >> 8) & 1, 8
                        if n["tfst"] and fb:
                            bits_v = fb
                            if not lsb:
                                byte_v = (byte_v << (8 - fb)) & 0xFF
                        n["tfst"] = 0
                else:
                    byte_v, last_v, bits_v = L.sh, b_lastb, b_nb
                if bits_v:
                    bit_v = byte_v & 1 if lsb else (byte_v >> 7) & 1
                    have_bit = 1
                    n["sh"] = (byte_v >> 1) if lsb else ((byte_v << 1) & 0xFF)
                    n["nb"] = bits_v - 1
                    n["lastb"] = last_v
                    if b_tskip == 0:
                        n["tcrc"] = self.crc_step(b_tcrc, bit_v, crefl, cw5, poly, cmask)
                    elif bits_v == 1:
                        n["tskip"] = b_tskip - 1
                    if bits_v == 1 and last_v:
                        n["tph"] = 1 if b_crc_app else 2
                        n["cleft"] = cw
            elif b_tph == 1:
                cv = (~b_tcrc) & M32 if cinv else b_tcrc
                bit_v = cv & 1 if crefl else (cv >> ((cw5 - 1) & 31)) & 1
                have_bit = 1
                n["tcrc"] = (b_tcrc >> 1) if crefl else ((b_tcrc << 1) & cmask)
                n["cleft"] = (L.cleft - 1) & 63
                if L.cleft == 1:
                    n["tph"] = 2
            else:
                if (endm == I.LE_NONE and code != I.LC_BMC) or (L.ein and ei_now == elen):
                    n.update(tx_on=0, se0=0, ein=0)
                    t_done = 1
                else:
                    lv = 1 if code != I.LC_BMC else (L.lvl if L.ein else 1 - L.lvl)
                    n.update(ei=ei_now, ein=1, lvl=lv,
                             se0=1 if (endm == I.LE_USB and ei_now < 2) else 0)
            if have_bit:
                if sones:
                    n["run"] = 0 if (is_stuff or not bit_v) else (b_run + 1) & 7
                    if not is_stuff and bit_v and n["run"] == sn:
                        n["spend"], n["sbit"] = 1, 0
                elif smode == I.LS_EQUAL:
                    n["run"] = 1 if (is_stuff or b_run == 0 or bit_v != b_runb) else (b_run + 1) & 7
                    n["runb"] = bit_v
                    if not is_stuff and n["run"] == sn:
                        n["spend"], n["sbit"] = 1, 1 - bit_v
                if code == I.LC_NRZI:
                    n["lvl"] = b_lvl if bit_v else 1 - b_lvl
                elif code == I.LC_MAN:
                    n["lvl"], n["cur"] = 1 - bit_v, bit_v
                elif code == I.LC_BMC:
                    n["lvl"], n["cur"] = 1 - b_lvl, bit_v
                else:
                    n["lvl"] = bit_v
        elif L.tx_on:
            n["tcnt"] = (L.tcnt - 1) & 0xFFFF
            if chk and L.tcnt == (period >> 1) and x != L.lvl:
                n["tx_on"], t_err = 0, 1
        if op_abort or init:
            n.update(tx_on=0, se0=0)
            t_done = t_err = tx_pop = 0

        # ---------------------------------------------------------- RX
        m = {r: getattr(L, r) for r in self.RX_REGS}
        r_byte = r_end = r_err = 0
        r_algn = 0
        raw_v = raw_ok = d_v = d_ok = 0
        rx_push, rx_byte = 0, 0
        edge_x = x ^ L.xq
        r_fnb = 0 if fb == 0 else 8 - fb
        r_crcb = 0
        half_c = 0xFF if (period >> 8) else period & 0xFF
        long_th = (half_c + (half_c >> 1)) & 0xFF
        end_th = 0xFE if long_th > 84 else (2 * long_th) & 0xFF
        t_iv = (L.mg + 1) & 0xFF
        if op_rx:
            m.update(rx_on=1, rwait=1, rprev=x, rsync=0 if (sync >> 8) & 1 else 1,
                     msync=0, mmid=0, rnb=0, rrun=0, rrunb=0, mg=0,
                     rcrc=crc_init & cmask, hs=0, rskip=(sync >> 13) & 7)
            m.update(rnb=r_fnb, rsh=0, rfst=1, rph=0, rbc=0)
        elif L.rx_on:
            if half_code:
                m["mg"] = L.mg if L.mg == 0xFF else L.mg + 1
                if edge_x:
                    m["mg"] = 0
                    if L.rwait:
                        m["rwait"] = 0
                        if code == I.LC_BMC:
                            m["msync"] = 1
                    elif code == I.LC_BMC:
                        if t_iv > long_th:
                            if L.mmid:
                                r_err = 1
                            else:
                                raw_v, raw_ok = 0, 1
                            m["mmid"] = 0
                        elif L.mmid:
                            raw_v, raw_ok = 1, 1
                            m["mmid"] = 0
                        else:
                            m["mmid"] = 1
                    elif t_iv > long_th:
                        if L.msync and not L.mmid:
                            r_err = 1
                        else:
                            raw_v, raw_ok = x, 1
                        m["msync"], m["mmid"] = 1, 1
                    elif L.msync:
                        if L.mmid:
                            m["mmid"] = 0
                        else:
                            raw_v, raw_ok = x, 1
                            m["mmid"] = 1
                elif L.msync and not L.rwait and L.mg >= end_th:
                    m["rx_on"], r_end = 0, 1
            else:
                if L.rwait:
                    if edge_x:
                        m["rwait"], m["rcnt"] = 0, period >> 1
                elif edge_x:
                    m["rcnt"] = period >> 1
                elif L.rcnt == 0:
                    m["rcnt"] = per1
                    raw_ok = 1
                    raw_v = (1 if x == L.rprev else 0) if code == I.LC_NRZI else x
                    m["rprev"] = x
                else:
                    m["rcnt"] = (L.rcnt - 1) & 0xFFFF
            if raw_ok:
                if sones:
                    # HDLC flags: N+1 ones then a 0 is a flag, a further 1 an
                    # abort; rrun is N+1 in between and 7 after an abort
                    if L.rrun == sn:
                        m["rrun"] = ((sn + 1) & 7) if (raw_v and hflag) else 0
                        if raw_v and not hflag:
                            r_err = 1
                    elif hflag and L.rrun == ((sn + 1) & 7):
                        r_algn = 1
                        if raw_v:
                            r_err, m["rrun"] = 1, 7
                        else:
                            r_end, m["rrun"] = 1, 0
                    elif hflag and L.rrun == 7 and raw_v:
                        m["rrun"] = 7
                    else:
                        m["rrun"] = (L.rrun + 1) & 7 if raw_v else 0
                        d_v, d_ok = raw_v, 1
                elif smode == I.LS_EQUAL:
                    if L.rrun == sn:
                        if raw_v == L.rrunb:
                            r_err = 1
                        m["rrun"], m["rrunb"] = 1, raw_v
                    else:
                        m["rrun"] = 1 if (L.rrun == 0 or raw_v != L.rrunb) else (L.rrun + 1) & 7
                        m["rrunb"] = raw_v
                        d_v, d_ok = raw_v, 1
                else:
                    d_v, d_ok = raw_v, 1
            if d_ok:
                if not L.rsync:
                    m["hs"] = ((d_v << 7) | (L.hs >> 1)) if lsb else (((L.hs << 1) | d_v) & 0xFF)
                    if m["hs"] == sync & 0xFF:
                        m["rsync"], m["rnb"], m["rskip"] = 1, r_fnb, (sync >> 13) & 7
                        m["rsh"], m["rfst"] = 0, 1
                else:
                    if L.rskip == 0:
                        m["rcrc"] = self.crc_step(L.rcrc, d_v, crefl, cw5, poly, cmask)
                    m["rsh"] = ((d_v << 7) | (L.rsh >> 1)) if lsb else (((L.rsh << 1) | d_v) & 0xFF)
                    m["rnb"] = (L.rnb + 1) & 15
                    if canf and L.rph == 1:
                        r_crcb = 1 if L.rleft <= cw else 0
                        m["rleft"] = (L.rleft - 1) & 0x7F
                        if L.rleft == 1:
                            if m["rrun"] == sn:
                                m["rph"] = 2
                            else:
                                m["rx_on"], r_end = 0, 1
                    if L.rnb == 7:
                        m["rnb"] = 0
                        sh = m["rsh"]
                        rx_byte = (sh >> r_fnb) if (lsb and L.rfst and fb) else sh
                        m["rfst"] = 0
                        if not r_crcb:
                            rx_push, r_byte = 1, 1
                        if L.rskip:
                            m["rskip"] = L.rskip - 1
                        if canf and L.rph == 0:
                            m["rbc"] = (L.rbc + 1) & 3
                            if L.rbc == 2:
                                dlc = min(sh & 15, 8)
                                if (sh >> 5) & 1:
                                    m["rx_on"], r_err = 0, 1
                                else:
                                    m["rph"] = 1
                                    m["rleft"] = ((0 if (sh >> 6) & 1 else dlc * 8) + cw) & 0x7F
            if canf and L.rph == 2 and raw_ok:
                m["rx_on"], r_end = 0, 1
            if r_algn:            # a flag or an abort: the next bit starts a frame
                m.update(rnb=r_fnb, rsh=0, rfst=1, rskip=(sync >> 13) & 7,
                         rcrc=crc_init & cmask)
        if op_rx_stop or init:
            m["rx_on"] = 0
            rx_push = r_byte = r_end = r_err = 0
        if op_crc_reset:
            m["rcrc"] = crc_init & cmask
        # crc_ok with flags: the check taken the cycle after each byte
        if op_rx:
            m["rpq"], m["rcok"] = 0, 0
        else:
            m["rpq"] = r_byte
            if L.rpq:
                m["rcok"] = self.crc_live(cfg, residue)

        self.nxt = (n, m, x)
        return tx_pop, rx_push, rx_byte, (t_done, r_byte, r_end, t_err | r_err)

    def commit(self):
        n, m, x = self.nxt
        for k, v in n.items():
            setattr(self, k, v)
        for k, v in m.items():
            setattr(self, k, v)
        self.xq = x

    def crc_live(self, cfg, residue):
        cw = (cfg >> 24) & 63
        cmask = M32 if cw >= 32 else (1 << cw) - 1
        return 1 if ((self.rcrc ^ residue) & cmask) == 0 else 0

    def crc_ok(self, cfg, residue):
        """The 'crc ok' level; with HDLC flags, as it was after the last byte."""
        if ((cfg >> 2) & 3) == I.LS_FLAGS:
            return self.rcok
        return self.crc_live(cfg, residue)

    def busy(self):
        return 1 if (self.tx_on or self.rx_on) else 0

    def pads(self, cfg, od, out_val, out_oe):
        """Override the output flops on the lane's channels while it transmits."""
        chp, chn = (cfg >> 8) & 15, (cfg >> 12) & 15
        own_p = self.tx_on and (cfg >> 16) & 1
        own_n = self.tx_on and (cfg >> 17) & 1
        lvl_p = 0 if self.se0 else self.lvl
        lvl_n = 0 if self.se0 else 1 - self.lvl
        val, oe = out_val, out_oe
        for c in range(13):
            hp, hn = own_p and chp == c, own_n and chn == c
            if hp or hn:
                lv = lvl_p if hp else lvl_n
                val = (val & ~(1 << c)) | (lv << c)
                if c < 8:
                    o = (1 - lv) if (od >> c) & 1 else 1
                    oe = (oe & ~(1 << c)) | (o << c)
        return val, oe


# ---------------------------------------------------------------- frame buffer
class Frame:
    """A line-for-line port of src/reflex_frame.sv."""
    REGS = ("rptr", "tptr", "waddr", "hwaddr", "hptr", "tleft", "bvalid", "blast",
            "tlast_q", "treq", "wpend", "hwpend", "hrreq", "bhead", "wbyte", "hwbyte",
            "hdata", "rd_who", "tx_cfg", "rx_cfg", "rx_cnt", "m_dout",
            "tsel", "rsel", "rbase", "go_pend", "go_crc")
    W_NONE, W_RULE, W_TX, W_HOST = 0, 1, 2, 3

    def __init__(self):
        for r in self.REGS:
            setattr(self, r, 0)
        self.mem = [0] * I.FBUF_SIZE
        self.nxt = None
        self.req = (False,) * 5

    # outputs from the current registers
    def b_empty(self):
        return 0 if self.bvalid else 1

    def b_head(self):
        return (self.blast << 8) | self.bhead

    def sr_load(self):
        return self.rd_who == self.W_RULE

    def tx_buf(self, exec_=False, mem_op=0, lane_op=0):
        # a plain TX op clears tsel and already takes its first byte from the FIFO
        plain_tx = exec_ and lane_op in (I.L_TX, I.L_TX_CRC) and mem_op != I.M_PTR
        return 1 if ((self.tx_cfg >> 31) & 1) or (self.tsel and not plain_tx) else 0

    def rx_buf(self):
        return 1 if ((self.rx_cfg >> 31) & 1) or self.rsel else 0

    def go(self, exec_, lane_op):
        """Start the lane on a slot whose first byte has arrived (and no rule
        lane operation this cycle)."""
        return bool(self.go_pend and self.bvalid and not (exec_ and lane_op))

    def step(self, wr_addr, wr_data, rd_data, wr_tx, wr_rx, wdata, exec_, mem_op, lane_op,
             cval, sr_n, b_pop, b_push, b_byte, init=0):
        F = self
        n = {r: getattr(F, r) for r in self.REGS}
        rule_acc = exec_ and mem_op in (I.M_LOAD, I.M_STORE)
        g_rule = rule_acc
        g_w = not g_rule and F.wpend
        g_t = not g_rule and not g_w and F.treq
        g_hw = not g_rule and not g_w and not g_t and F.hwpend
        g_hr = not g_rule and not g_w and not g_t and not g_hw and F.hrreq
        # bookkeeping for tests: who asked for the memory this cycle
        self.req = (g_rule, bool(F.wpend), bool(F.treq), bool(F.hwpend), bool(F.hrreq))
        ren = wen = 0
        addr = din = 0
        if g_rule:
            addr = F.rptr
            if mem_op == I.M_LOAD:
                ren = 1
            else:
                wen, din = 1, sr_n & 0xFF
        elif g_w:
            wen, addr, din = 1, F.waddr, F.wbyte
        elif g_t:
            ren, addr = 1, F.tptr
        elif g_hw:
            wen, addr, din = 1, F.hwaddr, F.hwbyte
        elif g_hr:
            ren, addr = 1, F.hptr

        n["rd_who"] = self.W_NONE
        if F.rd_who == self.W_TX:
            n.update(bhead=F.m_dout, blast=F.tlast_q, bvalid=1)
        if F.rd_who == self.W_HOST:
            n["hdata"] = F.m_dout
        if exec_ and mem_op == I.M_PTR:
            n["rptr"] = cval & 0x7FF
        if g_rule:
            n["rptr"] = (F.rptr + 1) & 0x7FF
            if mem_op == I.M_LOAD:
                n["rd_who"] = self.W_RULE
        if g_w:
            n["wpend"] = 0
        if b_push and F.rx_buf() and F.rx_cnt != 2048:
            n.update(wpend=1, wbyte=b_byte & 0xFF,
                     waddr=(F.rbase + (F.rx_cnt & 0x7FF)) & 0x7FF,
                     rx_cnt=F.rx_cnt + 1)
        if g_t:
            n.update(treq=0, rd_who=self.W_TX, tptr=(F.tptr + 1) & 0x7FF,
                     tleft=(F.tleft - 1) & 0xFFF, tlast_q=1 if F.tleft == 1 else 0)
        if b_pop and F.bvalid:
            n["bvalid"] = 0
            if F.tleft != 0:
                n["treq"] = 1
        if g_hw:
            n.update(hwpend=0, hrreq=1)
        if g_hr:
            n.update(hrreq=0, rd_who=self.W_HOST)
        if wr_addr:
            n.update(hptr=wdata & 0x7FF, hrreq=1)
        if wr_data:
            n.update(hwpend=1, hwbyte=wdata & 0xFF, hwaddr=F.hptr, hptr=(F.hptr + 1) & 0x7FF)
        if rd_data:
            n.update(hptr=(F.hptr + 1) & 0x7FF, hrreq=1)
        # lane ops of the executing rule: a slot ('ptr' in the same rule) or not
        slot = exec_ and mem_op == I.M_PTR
        is_tx = exec_ and lane_op in (I.L_TX, I.L_TX_CRC)
        is_rx = exec_ and lane_op == I.L_RX
        if self.go(exec_, lane_op):
            n["go_pend"] = 0
        if exec_ and lane_op == I.L_ABORT:
            n["go_pend"] = 0
        if is_tx and not slot:
            n["tsel"] = 0
            n["go_pend"] = 0       # a newer FIFO TX cancels a waiting slot start
        if is_rx and not slot:
            n["rsel"] = 0
        if is_tx and slot:
            ln = (cval >> 11) & 0x1F
            n.update(tptr=cval & 0x7FF, tleft=ln, bvalid=0, treq=1 if ln else 0, tsel=1,
                     go_pend=1 if ln else 0, go_crc=1 if lane_op == I.L_TX_CRC else 0)
            if n["rd_who"] == self.W_TX:
                n["rd_who"] = self.W_NONE        # a prefetch of the old frame: dropped
        if is_rx and slot:
            n.update(rbase=cval & 0x7FF, rx_cnt=0, wpend=0, rsel=1)
        if wr_tx:
            n.update(tx_cfg=wdata & 0x807FFFFF, tptr=wdata & 0x7FF, tleft=(wdata >> 11) & 0xFFF,
                     bvalid=0, treq=1 if (wdata >> 11) & 0xFFF else 0, tsel=0, go_pend=0)
            if n["rd_who"] == self.W_TX:
                n["rd_who"] = self.W_NONE
        if wr_rx:
            n.update(rx_cfg=wdata & 0x800007FF, rx_cnt=0, wpend=0, rsel=0, rbase=wdata & 0x7FF)
        if init:
            n["go_pend"] = 0
        # the memory: a write leaves the output register alone
        if wen:
            n["_write"] = (addr, din)
        elif ren:
            n["m_dout"] = F.mem[addr]
        self.nxt = n

    def commit(self):
        n = self.nxt
        w = n.pop("_write", None)
        if w is not None:
            self.mem[w[0]] = w[1]
        for k, v in n.items():
            setattr(self, k, v)
