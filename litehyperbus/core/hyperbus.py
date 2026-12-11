#
# This file is part of LiteHyperBus
#
# Copyright (c) 2019-2022 Florent Kermarrec <florent@enjoy-digital.fr>
# Copyright (c) 2019 Antti Lukats <antti.lukats@gmail.com>
# Copyright (c) 2021 Franck Jullien <franck.jullien@collshade.fr>
# SPDX-License-Identifier: BSD-2-Clause

from migen import *
from migen.genlib.misc import timeline

from litex.build.io import DifferentialOutput

from litex.soc.interconnect import wishbone

# HyperRAM -----------------------------------------------------------------------------------------

class HyperRAM(Module):
    """HyperRAM

    Provides a very simple/minimal HyperRAM core that should work with all FPGA/HyperRam chips:
    - FPGA vendor agnostic.
    - no setup/chip configuration (use default latency).

    This core favors portability and ease of use over performance.

    Read data integrity on the double-edge data port
    ------------------------------------------------
    A 32-bit Wishbone word is assembled from ``32 // dw`` external samples of
    ``dw`` bits (4 bytes on an 8-bit bus, 2 half-words on a 16-bit bus).  The
    device marks every genuinely delivered sample with a real RWDS strobe
    transition.  The receive framer below attributes the samples of the current
    command to those strobe events instead of trusting the fixed data-phase
    beat count:

    - a word whose required samples all carry real strobe events is confirmed
      with the original acknowledgement timing/data path ("complete tail");
    - a tail that stops after only the first sample (or where a sample never
      appears) gets its own bounded, observable partial/error state and is
      terminated through Wishbone ``err`` after ``tail_timeout`` system cycles;
      the missing tail is never filled with the next group's first sample;
    - framing is restarted from every new command, so an unpaired half from the
      previous tail can never become the first sample of the next command.

    When the RWDS input stays static for the whole read (legacy testbench /
    fixed-latency devices that do not toggle the read strobe), strobe framing
    stays inactive and the original timing/behavior is preserved exactly.

    All extra state is fixed and bounded by the in-flight word and the data
    width (a handful of registers and a small counter); no burst-sized memory
    and no latches are used.
    """
    def __init__(self, pads, latency=6, strobe_check=True, tail_timeout=24):
        self.pads = pads
        self.bus  = bus = wishbone.Interface()

        # Read-tail integrity configuration.
        self.strobe_check  = strobe_check
        self.tail_timeout  = tail_timeout

        # # #

        clk       = Signal()
        clk_phase = Signal(2)
        cs        = Signal()
        ca        = Signal(48)
        ca_active = Signal()
        sr        = Signal(48)
        sr_new    = Signal(48)
        dq        = self.add_tristate(pads.dq)   if not hasattr(pads.dq,   "oe") else pads.dq
        rwds      = self.add_tristate(pads.rwds) if not hasattr(pads.rwds, "oe") else pads.rwds
        dw        = len(pads.dq)                 if not hasattr(pads.dq,   "oe") else len(pads.dq.o)

        assert dw in [8, 16]

        # Drive Control Signals --------------------------------------------------------------------

        # Rst.
        if hasattr(pads, "rst_n"):
            self.comb += pads.rst_n.eq(1)

        # CSn.
        self.comb += pads.cs_n[0].eq(~cs)
        assert len(pads.cs_n) <= 2
        if len(pads.cs_n) == 2:
            self.comb += pads.cs_n[1].eq(1)

        # Clk.
        if hasattr(pads, "clk"):
            self.comb += pads.clk.eq(clk)
        else:
            self.specials += DifferentialOutput(clk, pads.clk_p, pads.clk_n)

        # Clock Generation (sys_clk/4) -------------------------------------------------------------
        self.sync += clk_phase.eq(clk_phase + 1)
        cases = {}
        cases[1] = clk.eq(cs) # Set pads clk on 90° (if cs is set)
        cases[3] = clk.eq(0)  # Clear pads clk on 270°
        self.sync += Case(clk_phase, cases)

        # Data Shift-In Register -------------------------------------------------------------------
        dqi = Signal(dw)
        self.sync += dqi.eq(dq.i) # Sample on 90° and 270°
        self.comb += [
            sr_new.eq(Cat(dqi, sr[:-dw])),
            If(ca_active,
                sr_new.eq(Cat(dqi[:8], sr[:-8])) # Only 8-bit during Command/Address.
            )
        ]
        self.sync += If(clk_phase[0] == 0, sr.eq(sr_new)) # Shift on 0° and 180°

        # Data Shift-Out Register ------------------------------------------------------------------
        # bus.dat_r is driven once, together with the strobe framer after the
        # framing signals are declared (see Strobe Receive Framer below).
        self.comb += [
            If(dq.oe,
                dq.o.eq(sr[-dw:]),
                If(ca_active,
                    dq.o.eq(sr[-8:]) # Only 8-bit during Command/Address.
                )
            )
        ]

        # Command generation -----------------------------------------------------------------------
        ashift = {8:1, 16:0}[dw]
        self.comb += [
            ca[47].eq(~bus.we),               # R/W#
            ca[45].eq(1),                     # Burst Type (Linear)
            ca[16:45].eq(bus.adr[3-ashift:]), # Row & Upper Column Address
            ca[ashift:3].eq(bus.adr),         # Lower Column Address
        ]

        # Latency count starts from the middle of the command (thus the -4). In fixed latency mode
        # (default), latency is 2 x Latency count. We have 4 x sys_clk per RAM clock:
        latency_cycles = (latency * 2 * 4) - 4

        # Bus Latch --------------------------------------------------------------------------------
        bus_adr   = Signal(32)
        bus_we    = Signal()
        bus_sel   = Signal(4)
        bus_latch = Signal()
        self.sync += If(bus_latch,
            If(bus.we,
                sr.eq(Cat(Signal(16), bus.dat_w)),
            ),
            bus_we.eq(bus.we),
            bus_sel.eq(bus.sel),
            bus_adr.eq(bus.adr)
        )

        # FSM (Sequencer) --------------------------------------------------------------------------
        cycles = Signal(8)
        first  = Signal()

        # Strobe-framed read reception state -------------------------------------------------------
        # One 32-bit Wishbone word is made of ``rx_nhalf`` dw-wide samples.
        rx_nhalf = 32 // dw
        assert rx_nhalf in (2, 4)
        # Registered RWDS input and its previous value, used to detect real strobe changes.
        rx_rwds_d    = Signal(len(rwds.i))
        rx_rwds_p    = Signal(len(rwds.i))
        rx_strobe_evt = Signal()
        # Per-command framing state (all registers, reset to 0).
        rx_mode      = Signal()          # a real strobe change was seen in this command
        rx_idx       = Signal(2)         # next sample slot inside the current word
        rx_bm        = Signal(rx_nhalf)  # validity bitmap of the current word (physical order)
        rx_word      = Signal(32)         # word being assembled (MSB first, physical order)
        rx_first     = Signal(dw)        # first accepted sample (observable partial payload)
        rx_pub       = Signal()          # rx_data holds a complete published word
        rx_data      = Signal(32)         # last complete word handed to the Wishbone bus
        rx_error     = Signal()          # latched incomplete-tail exception
        rx_tmo       = Signal(32)         # cycles waiting for the missing tail sample
        rx_tail_ack  = Signal()          # READ-TAIL: complete word resolved this cycle
        rx_tail_err  = Signal()          # READ-TAIL: timeout error response this cycle
        rx_slot_ok   = Signal()          # original read-ack slot is strobe-complete
        rx_in_phase  = Signal()          # FSM is in a read data/tail phase
        # Public, stable observation ports for the framing result.
        self.rx_state       = Signal(2)  # 0:idle 1:partial 2:complete 3:error
        self.rx_valid       = Signal()
        self.rx_error       = rx_error
        self.rx_partial     = Signal()
        self.rx_half_valid = rx_bm
        self.rx_data        = rx_data
        self.rx_first_half  = rx_first
        self.rx_timeout_cnt = rx_tmo

        self.submodules.fsm = fsm = FSM(reset_state="IDLE")
        fsm.act("IDLE",
            NextValue(first, 1),
            If(bus.cyc & bus.stb,
                If(clk_phase == 0,
                    NextValue(sr, ca),
                    NextState("SEND-COMMAND-ADDRESS")
                )
            )
        )
        fsm.act("SEND-COMMAND-ADDRESS",
            # Set CSn.
            cs.eq(1),
            # Send Command on DQ.
            ca_active.eq(1),
            dq.oe.eq(1),
            # Wait for 6*2 cycles...
            If(cycles == (6*2 - 1),
                NextState("WAIT-LATENCY")
            )
        )
        fsm.act("WAIT-LATENCY",
            # Set CSn.
            cs.eq(1),
            # Wait for Latency cycles...
            If(cycles == (latency_cycles - 1),
                # Latch Bus.
                bus_latch.eq(1),
                # Early Write Ack (to allow bursting).
                bus.ack.eq(bus.we),
                NextState("READ-WRITE-DATA0")
            )
        )
        states = {8:4, 16:2}[dw]
        for n in range(states):
            fsm.act(f"READ-WRITE-DATA{n}",
                # Set CSn.
                cs.eq(1),
                # Send Data on DQ/RWDS (for write).
                If(bus_we,
                    dq.oe.eq(1),
                    rwds.oe.eq(1),
                    *[rwds.o[dw//8-1-i].eq(~bus_sel[4-1-n*dw//8-i]) for i in range(dw//8)],
                ),
                # Wait for 2 cycles (since HyperRAM's Clk = sys_clk/4).
                If(cycles == (2 - 1),
                    # Set next default state (with rollover for bursts).
                    NextState(f"READ-WRITE-DATA{(n + 1)%states}"),
                    # On last state, see if we can continue the burst or if we should end it.
                    If(n == (states - 1),
                        NextValue(first, 0),
                        # Continue burst when a consecutive access is ready.
                        If(bus.stb & bus.cyc & (bus.we == bus_we) & (bus.adr == (bus_adr + 1)),
                            # Latch Bus.
                            bus_latch.eq(1),
                            # Early Write Ack (to allow bursting).
                            bus.ack.eq(bus.we)
                        # Else end the burst.
                        ).Elif(bus_we | ~first,
                            NextState("IDLE")
                        )
                    ),
                    # Read Ack (when dat_r ready).
                    If((n == 0) & ~first,
                        # In strobe-framed mode the original confirmation slot
                        # only acknowledges a word whose samples all carry real
                        # strobe events; an incomplete tail is diverted to the
                        # bounded READ-TAIL recovery/exception state instead of
                        # confirming a word assembled from stale/unpaired data.
                        If(rx_mode & ~bus_we,
                            bus.ack.eq(rx_slot_ok),
                            If(~rx_slot_ok,
                                NextState("READ-TAIL")
                            )
                        ).Else(
                            bus.ack.eq(~bus_we)
                        )
                    )
                )
            )
        # Strobe-framed tail recovery / explicit exception -------------------------------------
        # Reached only for a read word whose required strobe samples are not all
        # present at the normal confirmation slot.  The framer keeps attributing
        # real strobe events here: a late tail completes the word normally, while
        # the configured finite timeout raises an explicit Wishbone error.
        fsm.act("READ-TAIL",
            # Keep CSn low and the RAM clock running while resolving the tail.
            cs.eq(1),
            If(rx_tail_err,
                # Bounded failure: terminate the Wishbone transaction with ERR so
                # a standard master (bus.read) receives the error instead of a
                # false successful word.
                bus.ack.eq(1),
                bus.err.eq(1),
                NextState("IDLE")
            ).Elif(rx_tail_ack,
                # The missing tail sample actually arrived: deliver the complete
                # word through the normal handshake and continue a consecutive
                # burst exactly like the regular data states.
                bus.ack.eq(1),
                If(bus.stb & bus.cyc & (bus.we == bus_we) & (bus.adr == (bus_adr + 1)),
                    bus_latch.eq(1),
                    NextState("READ-WRITE-DATA0")
                ).Else(
                    NextState("IDLE")
                )
            ).Elif(~bus.cyc,
                # Master abandoned the transaction; the partial status remains
                # observable until the next command re-establishes the boundary.
                NextState("IDLE")
            )
        )
        fsm.finalize()
        self.sync += cycles.eq(cycles + 1)
        self.sync += If(fsm.next_state != fsm.state, cycles.eq(0))

        # Strobe Receive Framer --------------------------------------------------------------------
        # All of the following is ordinary clocked/synchronous logic (plus a few
        # combinational status muxes): every register has a single clock domain
        # and a reset value, so synthesis produces no latches and no multiple
        # drivers.  Storage is limited to the word currently in flight (32 bit),
        # its H validity bits, the first accepted half and a 16-bit timeout
        # counter; a long pause by the host/device does not allocate anything.
        _rx_ca   = fsm.encoding["SEND-COMMAND-ADDRESS"]
        _rx_d0   = fsm.encoding["READ-WRITE-DATA0"]
        _rx_last = fsm.encoding[f"READ-WRITE-DATA{states - 1}"]
        _rx_tail = fsm.encoding["READ-TAIL"]
        _rx_all  = (1 << rx_nhalf) - 1

        rx_res          = Signal(2)   # READ-TAIL resolution request: 0 none, 1 word, 2 error
        rx_slot_contrib = Signal(32)  # current half placed at its physical word position
        rx_word_next    = Signal(32)  # rx_word with the current half inserted

        # Register RWDS exactly like the DQ input (dqi) and detect changes.
        self.sync += [
            rx_rwds_d.eq(rwds.i),
            rx_rwds_p.eq(rx_rwds_d),
        ]
        self.comb += rx_strobe_evt.eq(rx_rwds_d != rx_rwds_p)

        # The framer only runs for a latched read command while the sequencer is
        # in a data state or in the tail recovery state.
        self.comb += rx_in_phase.eq(
            ~bus_we &
            (((fsm.state >= _rx_d0) & (fsm.state <= _rx_last)) |
             (fsm.state == _rx_tail))
        )

        # Qualify the original n==0/~first acknowledgement slot.  The edge being
        # consumed in the current cycle is included so a word whose last strobe
        # change arrives exactly at the slot is still confirmed by the original
        # path/timing (the "complete tail" case).
        self.comb += rx_slot_ok.eq(
            rx_mode &
            ((rx_bm == _rx_all) |
             (rx_strobe_evt & ((rx_bm | (1 << rx_idx)) == _rx_all)))
        )

        # READ-TAIL handshake outputs (one resolution cycle each).
        self.comb += [
            rx_tail_ack.eq((fsm.state == _rx_tail) & (rx_res == 1)),
            rx_tail_err.eq((fsm.state == _rx_tail) & (rx_res == 2)),
            # Single Wishbone read-data driver: original shift window on the
            # normal slot, latched strobe-attributed word on tail completion.
            bus.dat_r.eq(Mux(rx_tail_ack, rx_data, sr_new)),
        ]

        # Place a dw-wide sample at its physical position in the 32-bit word:
        # the first sample of a word is its most significant half/byte(s).
        rx_shift = {j: dw * (rx_nhalf - 1 - j) for j in range(rx_nhalf)}
        self.comb += Case(rx_idx, {
            j: rx_slot_contrib.eq(dqi << rx_shift[j]) for j in range(rx_nhalf)
        })
        self.comb += rx_word_next.eq(rx_word | rx_slot_contrib)

        # New command boundary (Command/Address phase): discard every trace of
        # the previous command's tail so an unpaired half can never become the
        # first sample of the next command.
        self.sync += If(fsm.state == _rx_ca,
            rx_mode.eq(0),
            rx_idx.eq(0),
            rx_bm.eq(0),
            rx_word.eq(0),
            rx_pub.eq(0),
            rx_data.eq(0),
            rx_error.eq(0),
            rx_tmo.eq(0),
            rx_first.eq(0),
            rx_res.eq(0),
        )
        # Drop a tail resolution request as soon as the sequencer leaves READ-TAIL.
        self.sync += If(fsm.state != _rx_tail, rx_res.eq(0))

        # Attribute real strobe events to physical samples and run the bounded
        # tail timer.
        self.sync += If(strobe_check & rx_in_phase & ~rx_error,
            If(rx_strobe_evt,
                rx_mode.eq(1),
                # Build the word in real physical order, independent of values:
                # even identical halves stay distinct slots ordered by strobes.
                If(rx_idx == 0,
                    rx_word.eq(rx_slot_contrib),
                    rx_bm.eq(1),
                    rx_first.eq(dqi),
                ).Else(
                    rx_word.eq(rx_word_next),
                    rx_bm.eq(rx_bm | (1 << rx_idx)),
                ),
                rx_tmo.eq(0),
                If(rx_idx == (rx_nhalf - 1),
                    # All required samples of this word carry real strobes.
                    rx_data.eq(rx_word_next),
                    rx_pub.eq(1),
                    rx_idx.eq(0),
                    # The bitmap of the finished word is kept until the next
                    # word's first event restarts it; the slot gate already used
                    # the current edge, so clear the assembled scratch word.
                    rx_word.eq(0),
                    If(fsm.state == _rx_tail,
                        rx_res.eq(1),
                    )
                ).Else(
                    rx_idx.eq(rx_idx + 1),
                )
            ).Else(
                # No strobe this cycle: bound the wait for a missing tail sample.
                If(rx_mode & (rx_bm != _rx_all),
                    rx_tmo.eq(rx_tmo + 1),
                )
            )
        )

        # Configured finite-time explicit exception for an incomplete tail that
        # is being resolved in READ-TAIL.  The counter is only 16 bit and the
        # limit is a constructor parameter, so arbitrarily large finite limits
        # remain representable by sizing the parameter/counter convention.
        self.sync += If(
            strobe_check & rx_in_phase & rx_mode & ~rx_error &
            (rx_bm != _rx_all) & (rx_tmo >= tail_timeout) &
            (fsm.state == _rx_tail),
            rx_error.eq(1),
            rx_res.eq(2),
        )

        # Stable public status encoding for observers/ILA/tests.
        self.sync += [
            self.rx_valid.eq(rx_pub),
            self.rx_partial.eq(rx_mode & (rx_bm != 0) & (rx_bm != _rx_all) & ~rx_error),
            self.rx_state.eq(
                Mux(rx_error, 3,
                Mux(rx_pub, 2,
                Mux(rx_mode, 1, 0)))),
        ]

    def add_tristate(self, pad):
        t = TSTriple(len(pad))
        self.specials += t.get_tristate(pad)
        return t
