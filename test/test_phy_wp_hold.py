#
# This file is part of LiteSPI.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

import unittest

from migen import *

from litex.build.io import SDROutput, SDRInput, SDRTristate, DDROutput, DDRTristate

from litespi.modules import S25FL128L
from litespi.opcodes import SpiNorFlashOpCodes as Codes
from litespi.phy.generic import LiteSPIPHY

# Helpers ------------------------------------------------------------------------------------------

class _Observed:
    pins = [] # (o, oe) pairs, one per lowered tristate, in specials order.

class _SimSDROutputImpl(Module):
    def __init__(self, dr):
        self.sync += dr.o.eq(dr.i)

class _SimSDROutput:
    @staticmethod
    def lower(dr):
        return _SimSDROutputImpl(dr)

class _SimIgnore:
    @staticmethod
    def lower(dr):
        return Module()

class _SimTristateImpl(Module):
    def __init__(self, o, oe):
        o_obs  = Signal().like(o)
        oe_obs = Signal().like(oe)
        _Observed.pins.append((o_obs, oe_obs))
        self.comb += [
            o_obs.eq(o),
            oe_obs.eq(oe),
        ]

class _SimSDRTristate:
    @staticmethod
    def lower(dr):
        return _SimTristateImpl(dr.o, dr.oe)

class _SimDDRTristate:
    @staticmethod
    def lower(dr):
        return _SimTristateImpl(dr.o1, dr.oe1)

def _x1_pads():
    return Record([("clk", 1), ("cs_n", 1), ("mosi", 1), ("miso", 1), ("wp", 1), ("hold", 1)])

def _x4_pads():
    return Record([("clk", 1), ("cs_n", 1), ("dq", 4)])

def _run(dut, generator):
    _Observed.pins = []
    run_simulation(dut, generator, special_overrides={
        SDROutput   : _SimSDROutput,
        SDRInput    : _SimIgnore,
        SDRTristate : _SimSDRTristate,
        DDROutput   : _SimIgnore,
        DDRTristate : _SimDDRTristate,
    })

# WP#/HOLD# Tests ----------------------------------------------------------------------------------

class TestLiteSPIWPHold(unittest.TestCase):
    def test_x1_wp_hold_high(self):
        for rate in ["1:1", "1:2"]:
            with self.subTest(rate=rate):
                dut       = Module()
                dut.pads  = pads = _x1_pads()
                dut.submodules.phy = LiteSPIPHY(pads, S25FL128L(Codes.READ_1_1_1), device="xc7a35t", rate=rate)
                levels = []

                def generator():
                    yield
                    levels.append(((yield pads.wp), (yield pads.hold)))

                _run(dut, generator())
                self.assertEqual(levels, [(1, 1)])

    def test_x4_dq2_dq3(self):
        for rate in ["1:1", "1:2"]:
            for read_cmd, program_cmd, high in [
                (Codes.READ_1_1_1, Codes.PP_1_1_1, 0b1100), # DQ2/DQ3 are WP#/HOLD#: driven high.
                (Codes.READ_1_1_4, Codes.PP_1_1_1, 0b0000), # Quad read: DQ2/DQ3 are data.
                (Codes.READ_1_1_1, Codes.PP_1_1_4, 0b0000), # Quad program: DQ2/DQ3 are data.
            ]:
                with self.subTest(rate=rate, read=read_cmd.code, program=program_cmd.code):
                    dut       = Module()
                    dut.pads  = pads = _x4_pads()
                    flash     = S25FL128L(read_cmd, program_cmd=program_cmd)
                    dut.submodules.phy = LiteSPIPHY(pads, flash, device="xc7a35t", rate=rate)
                    levels = []

                    def generator():
                        yield
                        o, oe = _Observed.pins[0]
                        levels.append(((yield o) & 0b1100, (yield oe) & 0b1100))

                    _run(dut, generator())
                    self.assertEqual(levels, [(high, high)])

    def test_x1_shared_wp_hold_selected_only(self):
        for rate in ["1:1", "1:2"]:
            with self.subTest(rate=rate):
                dut       = Module()
                dut.pads  = pads = _x1_pads()
                dut.submodules.phy = phy = LiteSPIPHY(pads, S25FL128L(Codes.READ_1_1_1), device="xc7a35t", rate=rate, shared=True)
                trace   = []

                def generator():
                    yield
                    # Select the target, then release it.
                    yield phy.cs.eq(1)
                    for _ in range(20):
                        yield
                    yield phy.cs.eq(0)
                    for _ in range(4):
                        yield

                def tracer():
                    wp_o, wp_oe     = _Observed.pins[0]
                    hold_o, hold_oe = _Observed.pins[1]
                    for _ in range(26):
                        yield
                        trace.append((
                            (yield pads.cs_n),
                            (yield wp_o), (yield wp_oe),
                            (yield hold_o), (yield hold_oe),
                        ))

                _run(dut, [generator(), tracer()])
                # WP#/HOLD# are only driven (high) while the target is selected: oe follows the
                # CS assertion, one cycle ahead of the registered cs_n output of the sim model.
                for t in range(len(trace) - 1):
                    cs_n_next = trace[t + 1][0]
                    for o, oe in [trace[t][1:3], trace[t][3:5]]:
                        self.assertEqual(oe, 1 if cs_n_next == 0 else 0)
                        self.assertEqual(o, 1)
                # Released before selection and after deselection.
                self.assertEqual(trace[0][2], 0)
                self.assertEqual(trace[-1][2], 0)

    def test_x4_shared_dq2_dq3_selected_only(self):
        for rate in ["1:1", "1:2"]:
            for read_cmd, program_cmd, high in [
                (Codes.READ_1_1_1, Codes.PP_1_1_1, 0b1100), # DQ2/DQ3 are WP#/HOLD#: driven high while selected.
                (Codes.READ_1_1_4, Codes.PP_1_1_1, 0b0000), # Quad read: DQ2/DQ3 are data, never held.
            ]:
                with self.subTest(rate=rate, read=read_cmd.code, program=program_cmd.code):
                    dut       = Module()
                    dut.pads  = pads = _x4_pads()
                    flash     = S25FL128L(read_cmd, program_cmd=program_cmd)
                    dut.submodules.phy = phy = LiteSPIPHY(pads, flash, device="xc7a35t", rate=rate, shared=True)
                    samples   = []

                    def generator():
                        yield
                        yield phy.cs.eq(1)
                        for _ in range(20):
                            yield
                        yield phy.cs.eq(0)
                        for _ in range(4):
                            yield

                    def tracer():
                        dq_o, dq_oe = _Observed.pins[0]
                        for _ in range(26):
                            yield
                            samples.append((
                                (yield pads.cs_n),
                                (yield dq_o) & 0b1100,
                                (yield dq_oe) & 0b1100,
                            ))

                    _run(dut, [generator(), tracer()])
                    # DQ2/DQ3 are only driven high while the target is selected (see x1 test).
                    for t in range(len(samples) - 1):
                        cs_n_next = samples[t + 1][0]
                        self.assertEqual(samples[t][2], high if cs_n_next == 0 else 0)
                        self.assertEqual(samples[t][1], high if cs_n_next == 0 else 0)
                    self.assertEqual(samples[0][2], 0)
                    self.assertEqual(samples[-1][2], 0)


if __name__ == "__main__":
    unittest.main()
