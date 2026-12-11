#
# This file is part of LiteHyperBus
#
# Copyright (c) 2019 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

import unittest

from migen import *

from litehyperbus.core.hyperbus import HyperRAM

def c2bool(c):
    return {"-": 1, "_": 0}[c]


class Pads: pass


class HyperRamPads:
    def __init__(self, dw=8):
        self.clk  = Signal()
        self.cs_n = Signal()
        self.dq   = Record([("oe", 1), ("o", dw),     ("i", dw)])
        self.rwds = Record([("oe", 1), ("o", dw//8),  ("i", dw//8)])


class TestHyperBus(unittest.TestCase):
    def test_hyperram_syntax(self):
        pads = Record([("clk", 1), ("cs_n", 1), ("dq", 8), ("rwds", 1)])
        hyperram = HyperRAM(pads)

        pads = Record([("clk_p", 1), ("clk_n", 1), ("cs_n", 1), ("dq", 8), ("rwds", 1)])
        hyperram = HyperRAM(pads)

    def test_hyperram_write(self):
        def fpga_gen(dut):
            yield from dut.bus.write(0x1234, 0xdeadbeef, sel=0b1001)
            yield

        def hyperram_gen(dut):
            clk     = "___--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--_______"
            cs_n    = "--________________________________________________________________------"
            dq_oe   = "__------------____________________________________________--------______"
            dq_o    = "002000048d000000000000000000000000000000000000000000000000deadbeef000000"
            rwds_oe = "__________________________________________________________--------______"
            rwds_o  = "____________________________________________________________----________"
            for i in range(3):
                yield
            for i in range(len(clk)):
                self.assertEqual(c2bool(clk[i]), (yield dut.pads.clk))
                self.assertEqual(c2bool(cs_n[i]), (yield dut.pads.cs_n))
                self.assertEqual(c2bool(dq_oe[i]), (yield dut.pads.dq.oe))
                self.assertEqual(int(dq_o[2*(i//2):2*(i//2)+2], 16), (yield dut.pads.dq.o))
                self.assertEqual(c2bool(rwds_oe[i]), (yield dut.pads.rwds.oe))
                self.assertEqual(c2bool(rwds_o[i]), (yield dut.pads.rwds.o))
                yield

        dut = HyperRAM(HyperRamPads())
        run_simulation(dut, [fpga_gen(dut), hyperram_gen(dut)], vcd_name="sim.vcd")

    def test_hyperram_read(self):
        def fpga_gen(dut):
            dat = yield from dut.bus.read(0x1234)
            self.assertEqual(dat, 0xdeadbeef)
            dat = yield from dut.bus.read(0x1235)
            self.assertEqual(dat, 0xcafefade)

        def hyperram_gen(dut):
            clk     = "___--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--_"
            cs_n    = "--________________________________________________________________________________"
            dq_oe   = "__------------____________________________________________________________________"
            dq_o    = "00a000048d000000000000000000000000000000000000000000000000000000000000000000000000"
            dq_i    = "0000000000000000000000000000000000000000000000000000000000deadbeefcafefade00000000"
            rwds_oe = "__________________________________________________________________________________"
            for i in range(3):
                yield
            for i in range(len(clk)):
                yield dut.pads.dq.i.eq(int(dq_i[2*(i//2):2*(i//2)+2], 16))
                self.assertEqual(c2bool(clk[i]), (yield dut.pads.clk))
                self.assertEqual(c2bool(cs_n[i]), (yield dut.pads.cs_n))
                self.assertEqual(c2bool(dq_oe[i]), (yield dut.pads.dq.oe))
                self.assertEqual(int(dq_o[2*(i//2):2*(i//2)+2], 16), (yield dut.pads.dq.o))
                self.assertEqual(c2bool(rwds_oe[i]), (yield dut.pads.rwds.oe))
                yield

        dut = HyperRAM(HyperRamPads())
        run_simulation(dut, [fpga_gen(dut), hyperram_gen(dut)], vcd_name="sim.vcd")

# Variable Initial Latency tests -------------------------------------------------------------------
#
# In variable initial latency mode the HyperRAM device announces, on RWDS during the command phase,
# whether this access needs the normal (RWDS low) or the extended (RWDS high) latency.  The level can
# change from one command to the next, even on the same device.  The controller must therefore gate
# the start of the data phase on the actual RWDS level instead of always waiting the fixed number of
# cycles, while keeping the steady-state burst bandwidth and the fixed-latency timing untouched.
#
# Each waveform character below is one sys_clk.  The device generator drives DQ/RWDS one sys_clk
# before the controller samples them, so the data word sits a couple of slots ahead of the
# controller's first internal data state.  The slot is deterministic for a given data width:
#   - 8-bit bus : first data byte slot = 31 + 2 * extended RAM clocks
#   - 16-bit bus: first data word slot = 30 + 2 * extended RAM clocks
# i.e. every additional extended RAM clock simply pushes the (still correctly aligned) data by one
# beat; the received word never changes with the announced wait length.

_REF_CLK = ("___--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__"
            "--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--__--")

def _extend_ref_clk(length):
    clk = _REF_CLK
    while len(clk) < length:
        clk += clk[-4:]
    return clk[:length]


class TestHyperBusVariableLatency(unittest.TestCase):
    def _run_read(self, dw, extra_clks, word, latency_timeout=40, length=160):
        """Simulate one variable-latency read and return the wishbone data."""
        clk      = _extend_ref_clk(length)
        slots    = len(clk)//2
        step     = dw//8                       # sys_clk slots per dw-wide beat
        chunks   = 4//step                     # dw-wide beats in a 32-bit word
        rwds_all = (1 << (dw//8)) - 1          # all RWDS bits high == extended wait
        base     = 31 if dw == 8 else 30

        # MSB-first data beats, each held for `step` sys_clk slots, shifted by the extended wait.
        dq = [0]*slots
        data_start = base + 2*extra_clks
        beats = [(word >> (dw*(chunks - 1 - p))) & (2**dw - 1) for p in range(chunks)]
        for p, beat in enumerate(beats):
            for q in range(step):
                idx = data_start + p*step + q
                if idx < slots:
                    dq[idx] = beat

        dut = HyperRAM(HyperRamPads(dw), variable_latency=True,
                       latency_timeout=latency_timeout)
        result = {}

        def fpga_gen(dut):
            result["data"] = yield from dut.bus.read(0x1234)

        def hyperram_gen(dut):
            extended_cycles = 0
            for _ in range(3):
                yield
            for i in range(len(clk)):
                yield dut.pads.dq.i.eq(dq[i//2])
                state = yield dut.fsm.state
                # FSM state 3 is WAIT-EXTENDED-LATENCY (only present in variable mode).
                if state == 3:
                    extended_cycles += 1
                    # Hold RWDS high for the requested number of extra RAM clocks (4 sys_clk each),
                    # then release it to signal that the data is now valid.
                    yield dut.pads.rwds.i.eq(
                        rwds_all if extended_cycles <= extra_clks*4 else 0)
                else:
                    extended_cycles = 0
                    yield dut.pads.rwds.i.eq(0)
                yield

        run_simulation(dut, [fpga_gen(dut), hyperram_gen(dut)])
        return result["data"]

    def test_variable_latency_read_8bit(self):
        # Normal latency (no extra wait) must not incur a spurious extended wait.
        self.assertEqual(self._run_read(8, 0, 0xdeadbeef), 0xdeadbeef)
        # Extended latency of varying length must still return the aligned word.
        for extra in (1, 2, 3, 4):
            self.assertEqual(self._run_read(8, extra, 0xdeadbeef), 0xdeadbeef)

    def test_variable_latency_read_16bit(self):
        self.assertEqual(self._run_read(16, 0, 0xdeadbeef), 0xdeadbeef)
        for extra in (1, 2, 3, 4):
            self.assertEqual(self._run_read(16, extra, 0xdeadbeef), 0xdeadbeef)

    def test_variable_latency_wait_change_between_accesses(self):
        # Two consecutive reads whose wait condition flips must each return their own word.
        for dw in (8, 16):
            self.assertEqual(self._run_read(dw, 3, 0xdeadbeef), 0xdeadbeef)
            self.assertEqual(self._run_read(dw, 0, 0xcafefade), 0xcafefade)

    def test_variable_latency_distinct_data(self):
        # A correct word equal to the previous access must still be reported correctly: the
        # controller may not substitute an already finished transaction's content.
        for dw in (8, 16):
            self.assertEqual(self._run_read(dw, 2, 0x11223344), 0x11223344)
            self.assertEqual(self._run_read(dw, 0, 0x11223344), 0x11223344)

    def _run_timeout(self, dw, latency_timeout=3, length=200):
        clk = _extend_ref_clk(length)
        rwds_all = (1 << (dw//8)) - 1
        dut = HyperRAM(HyperRamPads(dw), variable_latency=True,
                       latency_timeout=latency_timeout)
        result = {}

        def fpga_gen(dut):
            yield dut.bus.cyc.eq(1)
            yield dut.bus.stb.eq(1)
            yield dut.bus.we.eq(0)
            yield dut.bus.adr.eq(0x1000)
            for _ in range(length):
                yield
                if (yield dut.latency_timeout_error):
                    result["timeout"] = 1
                    break
            yield dut.bus.cyc.eq(0)
            yield dut.bus.stb.eq(0)

        def hyperram_gen(dut):
            for _ in range(3):
                yield
            for _ in range(len(clk)):
                # Device never releases RWDS: valid data never arrives.
                yield dut.pads.dq.i.eq(0)
                yield dut.pads.rwds.i.eq(rwds_all)
                yield

        run_simulation(dut, [fpga_gen(dut), hyperram_gen(dut)])
        return result.get("timeout", 0)

    def test_variable_latency_timeout(self):
        for dw in (8, 16):
            self.assertEqual(self._run_timeout(dw), 1)
