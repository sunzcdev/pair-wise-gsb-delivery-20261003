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


# Strobe-framed unpaired DDR sample tail tests -------------------------------------------------------
#
# A 32-bit word is assembled from 32//dw external samples (two 16-bit half-words
# on a 16-bit bus, four bytes on an 8-bit bus).  Every genuinely delivered sample
# is marked by a real RWDS strobe transition.  The waveforms below are
# cycle-accurate device models calibrated to the core's fixed latency/beat
# grid: with the request asserted at cycle 0 the first sample is driven at
# cycle 62 on a 2-cycle grid and the original first-word acknowledgement slot
# is cycle 65 (dw=16) / cycle 69 (dw=8).

def _wave_16_full(c):
    # Two real strobe changes (c=62: 0->1, c=64: 1->0) and the two halves.
    if 62 <= c < 100:
        return ((c // 2) & 1, 0x1234 if c < 64 else 0x5678)
    return None


def _wave_16_equal_halves(c):
    # Identical half values: validity must still follow the two strobe events.
    if 62 <= c < 100:
        return ((c // 2) & 1, 0x1234)
    return None


def _wave_16_first_half_only(c):
    # One real strobe change at c=62; the tail strobe never comes (the second
    # data position is driven but un-strobed / stale in a real failure).
    if c >= 62:
        return (1, 0x1234 if c < 64 else 0x5678)
    return None


def _wave_16_late_tail(c):
    # First strobe at c=62, missing tail strobe only arrives at c=72.
    if 62 <= c < 72:
        return (1, 0x1234 if c < 64 else 0x5678)
    if 72 <= c < 100:
        return (0, 0x5678)
    return None


def _wave_16_static_rwds(c):
    # Legacy device waveform: data present on the beat grid, RWDS never toggles.
    if c >= 62:
        return (0, 0x1234 if c < 64 else 0x5678)
    return None


def _wave_8_full(c):
    # Four byte samples DE AD BE EF, one strobe change per 2-cycle byte slot.
    if 62 <= c < 70:
        k = (c - 62) // 2
        return ((c // 2) & 1, (0xDE, 0xAD, 0xBE, 0xEF)[k])
    if 70 <= c < 100:
        return ((c // 2) & 1, 0xEF)
    return None


def _wave_8_first_byte_only(c):
    # Only the first byte (0xDE) carries a real strobe; the other three do not.
    if c >= 62:
        k = min((c - 62) // 2, 3)
        return (1, (0xDE, 0xAD, 0xBE, 0xEF)[k])
    return None


class TestHyperBusStrobeTail(unittest.TestCase):
    def _run_scripted(self, dw, wave, tail_timeout=24, strobe_check=True,
                      max_cycles=170, observe=3):
        """Run one manual Wishbone read driven by a scripted device waveform."""
        pads = HyperRamPads(dw=dw)
        dut  = HyperRAM(pads, tail_timeout=tail_timeout, strobe_check=strobe_check)
        cap  = {}

        def gen():
            yield dut.bus.adr.eq(0x1234)
            yield dut.bus.we.eq(0)
            yield dut.bus.cyc.eq(1)
            yield dut.bus.stb.eq(1)
            for c in range(max_cycles):
                w = wave(c)
                if w is not None:
                    rwds_level, dq_value = w
                    yield pads.rwds.i.eq(rwds_level)
                    yield pads.dq.i.eq(dq_value)
                yield
                if (yield dut.bus.ack):
                    cap["ack"] = {
                        "cycle":  c,
                        "err":    (yield dut.bus.err),
                        "data":   (yield dut.bus.dat_r),
                        "state":  (yield dut.rx_state),
                        "bm":     (yield dut.rx_half_valid),
                        "error":  (yield dut.rx_error),
                        "first":  (yield dut.rx_first_half),
                    }
                    # A real Wishbone master drops cyc/stb as soon as it sees
                    # ack; this keeps the published framing status stable.
                    yield dut.bus.cyc.eq(0)
                    yield dut.bus.stb.eq(0)
                    for _ in range(observe):
                        yield
                    cap["post"] = {
                        "state": (yield dut.rx_state),
                        "valid": (yield dut.rx_valid),
                        "data":  (yield dut.rx_data),
                        "bm":    (yield dut.rx_half_valid),
                        "error": (yield dut.rx_error),
                    }
                    return
            cap["noack"] = {
                "state": (yield dut.rx_state),
                "error": (yield dut.rx_error),
                "bm":    (yield dut.rx_half_valid),
                "tmo":   (yield dut.rx_timeout_cnt),
            }

        run_simulation(dut, gen())
        return cap

    def test_complete_16bit_tail_confirmed_by_original_slot(self):
        cap = self._run_scripted(16, _wave_16_full)
        ack = cap["ack"]
        # Same acknowledgement cycle/data as the original fixed-beat core.
        self.assertEqual(ack["cycle"], 65)
        self.assertEqual(ack["err"], 0)
        self.assertEqual(ack["data"], 0x12345678)
        # Independent complete state with both physical half slots valid.
        post = cap["post"]
        self.assertEqual(post["state"], 2)      # RX_COMPLETE
        self.assertEqual(post["valid"], 1)
        self.assertEqual(post["bm"], 0b11)
        self.assertEqual(post["data"], 0x12345678)
        self.assertEqual(post["error"], 0)

    def test_equal_half_values_keep_independent_strobe_order(self):
        cap = self._run_scripted(16, _wave_16_equal_halves)
        self.assertEqual(cap["ack"]["cycle"], 65)
        self.assertEqual(cap["ack"]["data"], 0x12341234)
        self.assertEqual(cap["post"]["state"], 2)
        self.assertEqual(cap["post"]["bm"], 0b11)
        self.assertEqual(cap["post"]["data"], 0x12341234)

    def test_complete_8bit_tail_preserves_byte_order(self):
        cap = self._run_scripted(8, _wave_8_full)
        self.assertEqual(cap["ack"]["cycle"], 69)
        self.assertEqual(cap["ack"]["err"], 0)
        self.assertEqual(cap["ack"]["data"], 0xDEADBEEF)
        post = cap["post"]
        self.assertEqual(post["state"], 2)
        self.assertEqual(post["bm"], 0b1111)
        self.assertEqual(post["data"], 0xDEADBEEF)

    def test_first_half_only_16bit_is_not_a_successful_word(self):
        cap = self._run_scripted(16, _wave_16_first_half_only, tail_timeout=10)
        # The false success at cycle 65 must be gone: the only acknowledgement
        # is the bounded error termination after the configured timeout.
        self.assertNotEqual(cap["ack"]["cycle"], 65)
        self.assertEqual(cap["ack"]["err"], 1)
        self.assertEqual(cap["ack"]["cycle"], 75)  # 65 slot + 10 cycle limit
        self.assertEqual(cap["ack"]["error"], 1)
        # Only the first physical half is marked valid and its payload retained.
        self.assertEqual(cap["ack"]["bm"], 0b01)
        self.assertEqual(cap["ack"]["first"], 0x1234)
        post = cap["post"]
        self.assertEqual(post["state"], 3)      # RX_ERROR
        self.assertEqual(post["error"], 1)
        self.assertEqual(post["bm"], 0b01)
        self.assertEqual(post["data"], 0)      # no fabricated complete word

    def test_default_timeout_makes_exception_visible_in_probe_window(self):
        cap = self._run_scripted(16, _wave_16_first_half_only, tail_timeout=24)
        self.assertEqual(cap["ack"]["err"], 1)
        self.assertTrue(65 < cap["ack"]["cycle"] <= 120, cap["ack"])
        self.assertEqual(cap["post"]["state"], 3)

    def test_first_byte_only_8bit_has_independent_partial_state(self):
        cap = self._run_scripted(8, _wave_8_first_byte_only, tail_timeout=10)
        self.assertEqual(cap["ack"]["err"], 1)
        self.assertEqual(cap["ack"]["cycle"], 75)
        self.assertEqual(cap["ack"]["bm"], 0b0001)
        self.assertEqual(cap["ack"]["first"], 0xDE)
        self.assertEqual(cap["post"]["state"], 3)
        self.assertEqual(cap["post"]["bm"], 0b0001)

    def test_late_tail_completes_before_timeout(self):
        cap = self._run_scripted(16, _wave_16_late_tail, tail_timeout=40)
        ack = cap["ack"]
        # The missing tail strobe arrives at c=72; the word is delivered through
        # the READ-TAIL recovery path within two cycles of the event.
        self.assertEqual(ack["cycle"], 74)
        self.assertEqual(ack["err"], 0)
        self.assertEqual(ack["data"], 0x12345678)
        post = cap["post"]
        self.assertEqual(post["state"], 2)
        self.assertEqual(post["valid"], 1)
        self.assertEqual(post["bm"], 0b11)
        self.assertEqual(post["data"], 0x12345678)
        self.assertEqual(post["error"], 0)

    def test_static_rwds_keeps_legacy_acknowledgement(self):
        # No strobe transitions at all: the original fixed-beat path is used.
        cap = self._run_scripted(16, _wave_16_static_rwds)
        self.assertEqual(cap["ack"]["cycle"], 65)
        self.assertEqual(cap["ack"]["err"], 0)
        self.assertEqual(cap["ack"]["data"], 0x12345678)
        self.assertEqual(cap["post"]["state"], 0)  # framing never armed

    def test_strobe_check_disabled_restores_old_behavior(self):
        cap = self._run_scripted(16, _wave_16_first_half_only,
                                 tail_timeout=10, strobe_check=False)
        # Explicit opt-out reproduces the legacy fixed-timing confirmation even
        # when the device only provides one strobe change.
        self.assertEqual(cap["ack"]["cycle"], 65)
        self.assertEqual(cap["ack"]["err"], 0)
        self.assertEqual(cap["ack"]["data"], 0x12345678)

    def test_new_command_does_not_borrow_previous_unpaired_half(self):
        pads = HyperRamPads(dw=16)
        dut  = HyperRAM(pads, tail_timeout=10)
        result = {}

        def gen():
            # ---- Command 1: only the first half is strobed; it errors ----
            yield dut.bus.adr.eq(0x08)
            yield dut.bus.we.eq(0)
            yield dut.bus.cyc.eq(1)
            yield dut.bus.stb.eq(1)
            for c in range(120):
                if c >= 62:
                    yield pads.rwds.i.eq(1)
                    yield pads.dq.i.eq(0x1234 if c < 64 else 0x5678)
                yield
                if (yield dut.bus.ack):
                    result["tx1"] = (c, (yield dut.bus.err),
                                     (yield dut.rx_error),
                                     (yield dut.rx_half_valid),
                                     (yield dut.rx_first_half))
                    break
            yield dut.bus.cyc.eq(0)
            yield dut.bus.stb.eq(0)
            for _ in range(8):
                yield
            yield pads.rwds.i.eq(0)
            yield pads.dq.i.eq(0)
            for _ in range(4):
                yield
            # ---- Command 2: a fresh complete word 0xAABBCCDD ----
            yield dut.bus.adr.eq(0x10)
            yield dut.bus.cyc.eq(1)
            yield dut.bus.stb.eq(1)
            for c in range(120):
                strobe = (c // 2) & 1 if 62 <= c < 100 else 0
                if c >= 62:
                    yield pads.rwds.i.eq(strobe)
                    yield pads.dq.i.eq(0xAABB if c < 64 else 0xCCDD)
                yield
                if (yield dut.bus.ack):
                    result["tx2_ack"] = (c, (yield dut.bus.err),
                                         (yield dut.bus.dat_r))
                    for _ in range(3):
                        yield
                    result["tx2_post"] = (
                        (yield dut.rx_state), (yield dut.rx_valid),
                        (yield dut.rx_data), (yield dut.rx_half_valid),
                        (yield dut.rx_error))
                    break
            yield dut.bus.cyc.eq(0)
            yield dut.bus.stb.eq(0)

        run_simulation(dut, gen())
        # First command: bounded error with only the 0x1234 first half retained.
        self.assertEqual(result["tx1"], (75, 1, 1, 0b01, 0x1234))
        # Second command: its own complete word, untouched by the old tail.
        self.assertEqual(result["tx2_ack"], (65, 0, 0xAABBCCDD))
        self.assertEqual(result["tx2_post"], (2, 1, 0xAABBCCDD, 0b11, 0))

    def test_continuous_strobe_burst_keeps_original_rate_and_order(self):
        for dw, expected, cadence in [
            (16, [0x00001000, 0x00001111, 0x00001222, 0x00001333], 4),
            (8,  [0x10000000, 0x10111111, 0x10222222, 0x10333333], 8),
        ]:
            pads = HyperRamPads(dw=dw)
            dut  = HyperRAM(pads)
            acks = []
            nbytes = 32 // dw

            def gen():
                yield dut.bus.we.eq(0)
                yield dut.bus.adr.eq(8)
                yield dut.bus.cyc.eq(1)
                yield dut.bus.stb.eq(1)
                for c in range(62 + 4 * nbytes * 2 + 30):
                    word_cadence = nbytes * 2
                    adr = 8 + max(0, (c - 63) // word_cadence)
                    if c >= 62:
                        beat = (c - 62) // 2
                        yield pads.rwds.i.eq((c // 2) & 1)
                        if dw == 16:
                            w, half = divmod(beat, 2)
                            word = 0x1000 + w * 0x111
                            data = (word >> 16) & 0xffff if half == 0 else word & 0xffff
                        else:
                            w, b = divmod(beat, 4)
                            word = 0x10000000 + w * 0x111111
                            data = (word >> (8 * (3 - b))) & 0xff
                        yield pads.dq.i.eq(data)
                    yield dut.bus.adr.eq(adr)
                    yield
                    if (yield dut.bus.ack):
                        acks.append((c, (yield dut.bus.dat_r), (yield dut.bus.err)))
                        if len(acks) == 4:
                            yield dut.bus.stb.eq(0)
                            yield dut.bus.cyc.eq(0)
                            return

            run_simulation(dut, gen())
            self.assertEqual(len(acks), 4, (dw, acks))
            self.assertEqual([a[1] for a in acks], expected, (dw, acks))
            self.assertTrue(all(a[2] == 0 for a in acks))
            cycles = [a[0] for a in acks]
            self.assertEqual([cycles[i + 1] - cycles[i] for i in range(3)],
                             [cadence] * 3, (dw, cycles))

    def test_wishbone_read_success_and_error_termination(self):
        # A standard Wishbone master using bus.read must receive the data on a
        # complete strobed transfer and a ValueError(bus error) on an unpaired
        # tail, rather than hanging or accepting a fabricated word.
        def device(pads, mode, tail_timeout):
            def gen(dut):
                for c in range(170):
                    if mode == "full" and 62 <= c < 100:
                        yield pads.rwds.i.eq((c // 2) & 1)
                        yield pads.dq.i.eq(0x1234 if c < 64 else 0x5678)
                    elif mode == "partial" and c >= 62:
                        yield pads.rwds.i.eq(1)
                        yield pads.dq.i.eq(0x1234 if c < 64 else 0x5678)
                    yield
            return gen

        # Complete transfer through the real bus.read generator.
        pads = HyperRamPads(dw=16)
        dut  = HyperRAM(pads)
        success = {}

        def master_ok(dut):
            try:
                success["data"] = yield from dut.bus.read(0x1234)
            except Exception as error:
                success["error"] = str(error)

        run_simulation(dut, [master_ok(dut), device(pads, "full", 24)(dut)])
        self.assertEqual(success.get("data"), 0x12345678, success)

        # Incomplete tail: bus.read must surface the Wishbone error.
        pads = HyperRamPads(dw=16)
        dut  = HyperRAM(pads, tail_timeout=10)
        failure = {}

        def master_err(dut):
            try:
                failure["data"] = yield from dut.bus.read(0x1234)
            except ValueError as error:
                failure["error"] = str(error)

        run_simulation(dut, [master_err(dut), device(pads, "partial", 10)(dut)])
        self.assertEqual(failure.get("error"), "bus error", failure)
        self.assertNotIn("data", failure)
