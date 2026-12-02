"""############################################################
# Filename: model.py
# Description: 	Cycle-accurate reference model of the REFLEX engine
# 
# - executes the encoded binary not .rfx
#
#
# Author: Supreet Gulavani (sgsupreetgulavani@gmail.com)
# Revision Date: 11/30/2026
############################################################"""

from . import isa as I

M16 = 0xFFFF
M32 = 0xFFFFFFFF
M40 = (1 << 40) - 1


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
        self.init_oe = 0
        self.init_val = 0
        self.msb_first = 0
        self.match = 0
        self.mask = 0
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
        self.now = 0
        self.stamp = 0
        self.meas = 0
        # data
        self.sr = 0
        self.cnt = 0
        self.tx = []           # entries {last, byte}: bit 8 tags the end of a message
        self.rx = []
        self.last_q = 0        # the byte last loaded from the TX FIFO was tagged last
        # streaming host frames
        self.st_tx = self.st_rx = 0
        self.st_n = 0
        self.ld_next = self.skip = self.pres_v = 0
        # bookkeeping for tests (not architectural state)
        self.fired = None      # (state, rule) matched in the last step, or None

    # outputs
    @property
    def uo_out(self):
        tdo = ((len(self.tx) == I.FIFO_DEPTH) if (self.st_tx and not self.st_rx)
               else (self.tdo_sr >> 31) & 1)
        return int(tdo) | (self.evt << 1) | (
            (1 if self.err else 0) << 2) | (((self.out_val >> 8) & 0x1F) << 3)

    @property
    def uio_out(self):
        return self.out_val & 0xFF & ~self.od

    @property
    def uio_oe(self):
        return self.out_oe

    # backdoor
    def load_rules(self, words, base=0):
        """Test backdoor: write rule words straight into the rule memory."""
        for i, w in enumerate(words):
            self.mem[base + i] = w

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
            return (self.now << 16) | self.meas
        if addr == I.CSR_ERROR:
            return self.err | (self.evt << 8)
        if addr == I.CSR_CHAN_CFG:
            return I.cfg_word(self.od, self.init_oe, self.init_val, self.msb_first)
        if addr == I.CSR_MATCH:
            return self.match | (self.mask << 8)
        if addr == I.CSR_FILTER:
            return self.filt_en
        if addr == I.CSR_ID:
            return I.ID_VALUE
        return 0

    # step
    def step(self, ui_in, uio_in):
        s = self
        pins_in = (uio_in & 0xFF) | (((ui_in >> 3) & 0x1F) << 8)
        host_in = ui_in & 7

        # host loader from current registers 
        tck = s.h_s2 & 1
        sel = ((s.h_s2 >> 1) & 1) == 0
        tdi = (s.h_s2 >> 2) & 1
        tck_rise = tck and not s.tck_p
        tck_fall = (not tck) and s.tck_p
        cmd_b = bool(s.sh_q and s.bitcnt == 8)
        cmd = s.shin & 0xFF
        streaming = bool(s.st_tx or s.st_rx)
        slot_end = bool(s.sh_q and streaming and s.st_n == 9)
        st_push = bool(slot_end and s.st_tx and (s.shin >> 9) & 1)
        st_pop = bool(slot_end and s.st_rx and s.pres_v)
        csr_re = cmd_b and ((s.shin >> 7) & 1) == 0
        csr_we = (s.sh_q and s.bitcnt == 40 and ((s.shin >> 39) & 1) == 1
                  and not streaming)
        if self.rx:
            e = self.rx[0]
            rx_word = 0x200 | (e & 0x1FF)              # {valid, last, byte}
        else:
            rx_word = 0
        n_st_tx, n_st_rx, n_st_n = s.st_tx, s.st_rx, s.st_n
        if not sel:
            n_st_tx = n_st_rx = n_st_n = 0
        elif cmd_b:
            n_st_tx = 1 if cmd in (I.STREAM_TX, I.STREAM_DX) else 0
            n_st_rx = 1 if cmd in (I.STREAM_RX, I.STREAM_DX) else 0
            n_st_n = 0
        elif s.sh_q and streaming:
            n_st_n = 0 if s.st_n == 9 else s.st_n + 1
        n_ld_next = 1 if (slot_end and s.st_rx) else 0
        n_skip, n_pres_v = s.skip, s.pres_v
        raddr = s.shin & 0x7F
        waddr = (s.shin >> 32) & 0x7F
        wdata = s.shin & M32

        n_bitcnt, n_shin, n_tdo = s.bitcnt, s.shin, s.tdo_sr
        if not sel:
            n_bitcnt = 0
        elif tck_rise:
            n_shin = ((s.shin << 1) | tdi) & M40
            n_bitcnt = min(s.bitcnt + 1, 63)
        n_sh_q = 1 if (sel and tck_rise) else 0
        if cmd_b and cmd in (I.STREAM_RX, I.STREAM_DX):
            n_tdo = rx_word << 22
            n_pres_v = rx_word >> 9
        elif s.ld_next:
            n_tdo = rx_word << 22
            n_pres_v = rx_word >> 9
            n_skip = 1
        elif csr_re:
            n_tdo = s._csr_read(raddr)
        elif sel and tck_fall and s.bitcnt >= 9:
            if s.skip:
                n_skip = 0
            else:
                n_tdo = (s.tdo_sr << 1) & M32

        w = (lambda a: csr_we and waddr == a)
        init = bool(w(I.CSR_CTRL) and (wdata & I.CTRL_INIT))
        step_p = bool(w(I.CSR_CTRL) and (wdata & I.CTRL_STEP))
        srst = bool(w(I.CSR_CTRL) and (wdata & I.CTRL_SRST))
        n_go_q = 1 if (w(I.CSR_CTRL) and (wdata & I.CTRL_GO)) else 0

        # rule memory port
        n_mem_dout = s.mem_dout
        n_rb_q = 0
        mem_write = None
        want_w = bool(w(I.CSR_RULE_HI))
        want_r = bool(w(I.CSR_RULE_ADDR) and (wdata >> 31) & 1)
        busy = s.phase == I.PH_FETCH and s.fcnt <= 3
        haddr = s.paddr if (s.wpend or s.rpend) else (s.rule_addr if want_w else wdata & 0xFF)
        n_wpend = 1 if (want_w or s.wpend) and busy else 0
        n_rpend = 1 if (want_r or s.rpend) and busy else 0
        n_paddr = s.rule_addr if want_w else (wdata & 0xFF if want_r else s.paddr)
        if busy:
            n_mem_dout = s.mem[(s.state << 2) | (s.fcnt & 3)]
        elif want_w or s.wpend:
            mem_write = (haddr, (wdata << 32) | s.rule_lo)
        elif want_r or s.rpend:
            n_mem_dout = s.mem[haddr]
            n_rb_q = 1

        # engine: events and match
        fe = s.filt_en
        lvl = ((s.s2 & ~fe) | (s.fv & fe)) & 0x1FFF
        lvl_prev = ((s.prev & ~fe) | (s.fq & fe)) & 0x1FFF
        s.lvl = lvl
        rise = lvl & ~lvl_prev & 0x1FFF
        fall = ~lvl & lvl_prev & 0x1FFF
        active = bool((s.run or s.stepping) and s.phase != I.PH_IDLE)
        evA = 1 if (active and s.runA and s.tA <= 2) else 0
        evB = 1 if (active and s.runB and s.tB <= 2) else 0
        live = rise | (fall << 13) | (evA << 26) | (evB << 27) | (s.go_q << 28)
        seen = live | s.pend
        active = bool((s.run or s.stepping) and s.phase != I.PH_IDLE)
        armed = active and s.phase == I.PH_READY

        cntz = 1 if s.cnt == 0 else 0
        mtch = 1 if ((s.sr ^ s.match) & s.mask) == 0 else 0
        txne = 1 if s.tx else 0
        qv = lvl | (cntz << 13) | (mtch << 14) | (txne << 15)

        hits = [i for i in range(4)
                if armed and s._match(s.cache[i], seen, qv, cntz, mtch, txne)]
        fire = bool(hits)
        sel_rule = hits[0] if hits else 0
        keep = 0
        for i in hits[1:]:
            keep |= s._event(s.cache[i])
        if hits:
            keep &= ~s._event(s.cache[sel_rule])
        s.fired = (s.state, sel_rule) if fire else None

        # defaults for next values
        n_state, n_phase, n_fcnt = s.state, s.phase, s.fcnt
        n_cache = s.cache
        n_act, n_snap = s.act, s.snap
        n_stepping = 1 if step_p else s.stepping
        n_run = s.run
        n_val, n_oe = s.out_val, s.out_oe
        n_sr, n_cnt = s.sr, s.cnt
        n_last = s.last_q
        n_err, n_evt = s.err, s.evt
        n_stamp, n_meas = s.stamp, s.meas
        loadA = loadB = None
        stopA = stopB = False
        tx_pop = False
        rx_push = None

        # sequencer
        if s.phase == I.PH_FETCH:
            if s.fcnt >= 1:
                n_cache = list(s.cache)
                n_cache[s.fcnt - 1] = s.mem_dout
            if s.fcnt == 4:
                n_phase = I.PH_READY
            n_fcnt = s.fcnt + 1
        elif s.phase == I.PH_READY:
            if fire:
                n_act = s.cache[sel_rule]
                n_snap = lvl
                n_phase = I.PH_EXEC
        elif s.phase == I.PH_EXEC:
            f = I.unpack(s.act)
            outbit_pre = (s.sr >> 7) & 1 if s.msb_first else s.sr & 1
            ss = f["smp_src"]
            if ss < I.N_PINS:
                smp = (s.snap >> ss) & 1
            elif ss == I.SMP_ONE:
                smp = 1
            elif ss == I.SMP_DATA:
                smp = outbit_pre
            else:
                smp = 0
            cval = s.const[f["const_idx"]]

            d = f["data_op"]
            if d == I.D_SHIFT:
                if s.msb_first:
                    n_sr = ((s.sr << 1) | smp) & 0xFF
                else:
                    n_sr = (s.sr >> 1) | (smp << 7)
            elif d == I.D_LOAD_TX:
                if s.tx:
                    n_sr = s.tx[0] & 0xFF
                    n_last = (s.tx[0] >> 8) & 1
                    tx_pop = True
                else:
                    n_sr = 0xFF
                    n_last = 0
                    n_err |= I.ERR_TX_UNF
            elif d == I.D_STORE_RX:
                rx_push = s.sr
            elif d == I.D_STORE_RX_LAST:
                rx_push = s.sr | 0x100
            elif d == I.D_XCHG:
                rx_push = s.sr
                if s.tx:
                    n_sr = s.tx[0] & 0xFF
                    n_last = (s.tx[0] >> 8) & 1
                    tx_pop = True
                else:
                    n_sr = 0xFF
                    n_last = 0
            elif d == I.D_LOAD_CONST:
                n_sr = cval & 0xFF
            elif d == I.D_LOAD_MEAS:
                n_sr = s.meas & 0xFF
            outbit_post = (n_sr >> 7) & 1 if s.msb_first else n_sr & 1

            c = f["cnt_op"]
            if c == I.C_DEC:
                n_cnt = s.cnt - 1 if s.cnt else 0
            elif c == I.C_LOAD8:
                n_cnt = 8
            elif c == I.C_LOAD_CONST:
                n_cnt = cval & 0xFF

            ac = f["alt_cond"]
            if ac == I.A_CNTZ:
                alt = n_cnt == 0
            elif ac == I.A_SAMPLE:
                alt = smp == 1
            elif ac == I.A_MATCH:
                alt = ((n_sr ^ s.match) & s.mask) == 0
            else:
                alt = False
            nxt = (f["next"] | 1) if alt else f["next"]

            if alt or not f["f_alt_only"]:
                if f["f_event"]:
                    n_evt = 1
                if f["f_error"]:
                    n_err |= I.ERR_RULE
                if f["f_halt"]:
                    n_run = 0
            n_stepping = 1 if step_p else 0

            bits = {I.P_LOW: 0, I.P_HIGH: 1, I.P_DATA: outbit_pre,
                    I.P_NEXT: outbit_post, I.P_SAMPLE: smp}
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
                        n_oe &= ~m
                    elif op == I.P_TOGGLE:
                        n_oe ^= m
                    else:
                        n_oe = (n_oe & ~m) | ((bits[op] ^ 1) << ch)
                else:
                    if op == I.P_RELEASE:
                        if ch < 8:
                            n_oe &= ~m
                    elif op == I.P_TOGGLE:
                        n_val ^= m
                        if ch < 8:
                            n_oe |= m
                    else:
                        n_val = (n_val & ~m) | (bits[op] << ch)
                        if ch < 8:
                            n_oe |= m

            t = f["tmr_op"]
            dbl = min(s.meas << 1, M16)
            if t in (I.T_A_CONST, I.T_CAPTURE_A_CONST):
                loadA = cval
            elif t == I.T_A_MEAS:
                loadA = s.meas
            elif t == I.T_A_MEAS_HALF:
                loadA = s.meas >> 1
            elif t == I.T_A_MEAS_DBL:
                loadA = dbl
            elif t in (I.T_B_CONST, I.T_CAPTURE_B_CONST):
                loadB = cval
            elif t == I.T_B_MEAS:
                loadB = s.meas
            elif t == I.T_B_MEAS_HALF:
                loadB = s.meas >> 1
            elif t == I.T_B_MEAS_DBL:
                loadB = dbl
            elif t in (I.T_A_ADD, I.T_B_ADD):
                isA = t == I.T_A_ADD
                run, cnt, late = ((s.runA, s.tA, s.lateA) if isA else (s.runB, s.tB, s.lateB))
                if run:
                    v = (cnt - 1 + cval) & M16
                elif late == 255:
                    v = cval
                elif cval <= late + 1:
                    v = 2
                    n_err |= I.ERR_OVERRUN
                else:
                    v = (cval - late) & M16
                if isA:
                    loadA = v
                else:
                    loadB = v
            elif t == I.T_STOP_A:
                stopA = True
            elif t == I.T_STOP_B:
                stopB = True
            if t in (I.T_CAPTURE, I.T_CAPTURE_A_CONST, I.T_CAPTURE_B_CONST):
                n_meas = (s.now - s.stamp) & M16
                n_stamp = s.now

            n_state = nxt
            if nxt != s.state:
                n_phase = I.PH_FETCH
                n_fcnt = 0
            else:
                n_phase = I.PH_READY

        # sticky event latches
        if active and (s.pend & live):
            n_err |= I.ERR_OVERRUN
        if not active:
            n_pend = s.pend
        elif armed:
            n_pend = keep
        else:
            n_pend = s.pend | live
        if loadA is not None or stopA:
            n_pend &= ~(1 << 26)
        if loadB is not None or stopB:
            n_pend &= ~(1 << 27)

        # timers
        n_tA, n_runA, n_tB, n_runB = s.tA, s.runA, s.tB, s.runB
        n_lateA, n_lateB = s.lateA, s.lateB
        if active:
            n_lateA = 0 if (s.runA and s.tA <= 2) else min(255, s.lateA + 1)
            n_lateB = 0 if (s.runB and s.tB <= 2) else min(255, s.lateB + 1)
        if loadA is not None:
            n_tA, n_runA = loadA, 1
        elif stopA:
            n_runA = 0
        elif s.runA and active:
            if s.tA <= 2:
                n_runA = 0
            else:
                n_tA = s.tA - 1
        if loadB is not None:
            n_tB, n_runB = loadB, 1
        elif stopB:
            n_runB = 0
        elif s.runB and active:
            if s.tB <= 2:
                n_runB = 0
            else:
                n_tB = s.tB - 1

        # FIFOs
        n_tx, n_rx = s.tx, s.rx
        tx_push = w(I.CSR_TX_FIFO) or st_push
        tx_data = (s.shin & 0x1FF) if st_push else (wdata & 0x1FF)
        rx_pop = (csr_re and raddr == I.CSR_RX_FIFO) or st_pop
        if tx_push or tx_pop:
            n_tx = list(s.tx)
            if tx_pop:
                n_tx.pop(0)
            if tx_push:
                if len(s.tx) < I.FIFO_DEPTH:
                    n_tx.append(tx_data)
                else:
                    n_err |= I.ERR_TX_OVF
        if rx_push is not None or rx_pop:
            n_rx = list(s.rx)
            if rx_pop and s.rx:
                n_rx.pop(0)
            if rx_push is not None:
                if len(s.rx) < I.FIFO_DEPTH:
                    n_rx.append(rx_push)
                else:
                    n_err |= I.ERR_RX_OVF

        # CSR writes (override engine)
        n_rule_addr, n_rule_lo, n_rule_hi = s.rule_addr, s.rule_lo, s.rule_hi
        n_const_addr = s.const_addr
        if s.rb_q:
            n_rule_lo = s.mem_dout & M32
            n_rule_hi = (s.mem_dout >> 32) & M32
        if csr_we:
            if waddr == I.CSR_CTRL:
                n_run = wdata & 1
            elif waddr == I.CSR_RULE_ADDR:
                n_rule_addr = wdata & 0xFF
            elif waddr == I.CSR_RULE_LO:
                n_rule_lo = wdata
            elif waddr == I.CSR_RULE_HI:
                n_rule_hi = wdata
                n_rule_addr = (s.rule_addr + 1) & 0xFF
            elif waddr == I.CSR_CONST_ADDR:
                n_const_addr = wdata & 0xF
            elif waddr == I.CSR_CONST_DATA:
                s.const = list(s.const)
                s.const[s.const_addr] = wdata & M16
                n_const_addr = (s.const_addr + 1) & 0xF
            elif waddr == I.CSR_ERROR:
                n_err &= ~(wdata & I.ERR_ALL)
                if wdata & I.EVT_CLEAR:
                    n_evt = 0
            elif waddr == I.CSR_CHAN_CFG:
                s.od = wdata & 0xFF
                s.init_oe = (wdata >> 8) & 0xFF
                s.init_val = (wdata >> 16) & 0x1FFF
                s.msb_first = (wdata >> 31) & 1
            elif waddr == I.CSR_MATCH:
                s.match = wdata & 0xFF
                s.mask = (wdata >> 8) & 0xFF
            elif waddr == I.CSR_FILTER:
                s.filt_en = wdata & 0x1FFF
        if srst:
            n_tx, n_rx = [], []
            n_err, n_evt = 0, 0
        if init:
            n_state, n_phase, n_fcnt = 0, I.PH_FETCH, 0
            n_val, n_oe = s.init_val, s.init_oe
            n_pend = 0
            n_runA = n_runB = 0
            n_lateA = n_lateB = 255
            n_cnt = n_sr = 0
            n_last = 0
            n_stepping = 1 if step_p else 0

        # commit 
        if mem_write is not None:
            s.mem[mem_write[0]] = mem_write[1]
        s.h_s2, s.h_s1 = s.h_s1, host_in
        s.tck_p = tck
        s.bitcnt, s.shin, s.sh_q, s.tdo_sr = n_bitcnt, n_shin, n_sh_q, n_tdo
        s.st_tx, s.st_rx, s.st_n = n_st_tx, n_st_rx, n_st_n
        s.ld_next, s.skip, s.pres_v = n_ld_next, n_skip, n_pres_v
        s.last_q = n_last
        s.go_q, s.rb_q = n_go_q, n_rb_q
        s.run, s.stepping = n_run, n_stepping
        s.rule_addr, s.rule_lo, s.rule_hi = n_rule_addr, n_rule_lo, n_rule_hi
        s.const_addr = n_const_addr
        s.err, s.evt = n_err, n_evt
        s.mem_dout = n_mem_dout
        s.wpend, s.rpend, s.paddr = n_wpend, n_rpend, n_paddr
        ones = s.s2 & s.prev & s.h2 & s.h3
        zeros = ~(s.s2 | s.prev | s.h2 | s.h3)
        s.fq, s.fv = s.fv, (s.fv | ones) & ~zeros & 0x1FFF
        s.h3, s.h2 = s.h2, s.prev
        s.prev, s.s2, s.s1 = s.s2, s.s1, pins_in
        s.pend = n_pend
        s.out_val, s.out_oe = n_val, n_oe & 0xFF
        s.state, s.phase, s.fcnt = n_state, n_phase, n_fcnt & 7
        s.cache, s.act, s.snap = n_cache, n_act, n_snap
        s.tA, s.runA, s.tB, s.runB = n_tA, n_runA, n_tB, n_runB
        s.lateA, s.lateB = n_lateA, n_lateB
        s.now = (s.now + 1) & M16
        s.stamp, s.meas = n_stamp, n_meas
        s.sr, s.cnt = n_sr, n_cnt
        s.tx, s.rx = n_tx, n_rx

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
