#
# This file is part of LiteJESD204
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

import unittest

from migen import *

from litex.soc.interconnect import stream

from litejesd204.common import *
from litejesd204.core import LiteJESD204BCoreRX, LiteJESD204BCoreControl, SkewFIFOSnapshot
from litejesd204.core_204c import LiteJESD204CCoreRX, LiteJESD204CCoreControl

from test.test_core_204c import FakePHY as FakePHY204C

# Deep Skew FIFO monitoring: an arm pulse latches every lane level in one jesd clock, the packed
# words and the generation tag cross to sys as whole words, so software can tell that all the words
# of a read come from the same captured window.


class FakePHY204B(Module):
    def __init__(self, n):
        self.n        = n
        self.sink     = stream.Endpoint([("data", 32), ("ctrl", 4)])
        self.source   = stream.Endpoint([("data", 32), ("ctrl", 4)])
        self.rx_align = Signal()


def settings_204b(k=32):
    ps = JESD204BPhysicalSettings(l=2, m=2, n=16, np=16)
    ts = JESD204BTransportSettings(f=2, s=1, k=k, cs=0)
    return JESD204BSettings(ps, ts, did=0x5a, bid=0x5)


def settings_204c(e=2):
    ps = JESD204BPhysicalSettings(l=2, m=4, n=16, np=16)
    ts = JESD204BTransportSettings(f=4, s=1, k=32, cs=0)
    return JESD204CSettings(ps, ts, did=0x5a, bid=0x5, e=e)


class SnapshotDUT(Module):
    """Wraps the bare snapshot with sys/jesd domains; levels are driven straight from the test."""
    def __init__(self, nlanes=2, depth=512):
        self.clock_domains.cd_sys  = ClockDomain()
        self.clock_domains.cd_jesd = ClockDomain()
        self.levels = [Signal(max=depth + 1) for _ in range(nlanes)]
        self.depths = [depth] * nlanes
        self.submodules.snapshot = SkewFIFOSnapshot(self.levels, self.depths)


class StubFIFO:
    """Minimal stand-in for a SyncFIFO exposing the level and depth the control reads."""
    def __init__(self, depth):
        self.depth = depth
        self.level = Signal(max=depth + 1)


class StubCore(Module):
    """RX-like core with drivable skew FIFO levels, enough to exercise the control CSR path."""
    def __init__(self, nlanes=2, depth=1024):
        self.enable       = Signal()
        self.jsync        = Signal()
        self.ready        = Signal()
        self.stpl_enable  = Signal()
        self.skew_fifos   = [StubFIFO(depth) for _ in range(nlanes)]
        self.lmfc         = Record([("load", 8)])
        self.stpl         = Record([("errors", 32)])


class ControlDUT(Module):
    def __init__(self, nlanes=2, depth=1024):
        self.clock_domains.cd_sys  = ClockDomain()
        self.clock_domains.cd_jesd = ClockDomain()
        self.submodules.core    = StubCore(nlanes, depth)
        self.submodules.control = LiteJESD204BCoreControl(self.core, with_skew_snapshot=True)


def wait_gen(dut, target, cycles=60):
    for _ in range(cycles):
        if (yield dut.snapshot.gen) == target:
            return True
        yield
    return False


def arm_once(dut):
    # sys process: one 0 -> 1 -> 0 level change, which the edge detector turns into a pulse.
    yield dut.snapshot.arm.eq(1)
    yield
    yield dut.snapshot.arm.eq(0)
    yield


class TestSkewFIFOSnapshot(unittest.TestCase):
    def test_atomic_capture_and_hold(self):
        # Two lanes at the levels that the compact 8-bit read cannot tell apart (257 and 513).
        # A second arm happens while lane 1 keeps advancing; the first result must stay latched,
        # and every capture is one jesd-clock, atomic window.
        dut  = SnapshotDUT(nlanes=2, depth=1024)
        seen = []
        go   = Signal()  # sys -> jesd: an arm pulse has been issued.

        def jesd(dut):
            yield dut.levels[0].eq(257)
            yield dut.levels[1].eq(513)
            # Wait for the first arm, then read the first window.
            for _ in range(200):
                if (yield go):
                    break
                yield
            self.assertTrue((yield from wait_gen(dut, 1)))
            seen.append(((yield dut.snapshot.packed[0:16]),
                         (yield dut.snapshot.packed[16:32])))
            # Lane 1 advances while the first snapshot stays latched.
            for v in range(513, 520):
                yield dut.levels[1].eq(v)
                self.assertEqual((yield dut.snapshot.packed[16:32]), 513)
                yield
            # Wait for the second arm, then read the new window.
            for _ in range(200):
                if not (yield go):
                    break
                yield
            for _ in range(200):
                if (yield go):
                    break
                yield
            self.assertTrue((yield from wait_gen(dut, 2)))
            seen.append(((yield dut.snapshot.packed[0:16]),
                         (yield dut.snapshot.packed[16:32])))
            # Unconfigured lanes (2..7) always read the invalid marker, never zero.
            for n in range(2, 8):
                self.assertEqual((yield dut.snapshot.packed[16*n:16*(n + 1)]),
                    dut.snapshot.invalid)

        def sys(dut):
            yield from arm_once(dut)
            yield go.eq(1)
            for _ in range(25):  # Keep the first handshake high while jesd reads.
                yield
            yield go.eq(0)
            yield
            yield from arm_once(dut)
            yield go.eq(1)
            for _ in range(40):
                yield

        run_simulation(dut, {"jesd": jesd(dut), "sys": sys(dut)},
            clocks={"sys": 10, "jesd": 7})
        self.assertEqual(seen[0], (257, 513))
        self.assertEqual(seen[1], (257, 519))
        self.assertNotEqual(dut.snapshot.invalid, 0)

    def test_arm_held_high_captures_once(self):
        # A held arm level edges once: holding it high never produces a second, runaway capture.
        dut  = SnapshotDUT(nlanes=1, depth=64)
        gens = []

        def jesd(dut):
            yield dut.levels[0].eq(7)
            for _ in range(60):
                gens.append((yield dut.snapshot.gen))
                yield

        def sys(dut):
            yield dut.snapshot.arm.eq(1)  # Stays 1 for the whole run: only the edge arms.
            for _ in range(60):
                yield

        run_simulation(dut, {"jesd": jesd(dut), "sys": sys(dut)},
            clocks={"sys": 10, "jesd": 7})
        self.assertIn(1, gens)
        self.assertEqual(max(gens), 1)

    def test_empty_vs_unconfigured(self):
        # An empty configured lane reads 0; a lane that does not exist reads the invalid marker.
        dut    = SnapshotDUT(nlanes=1, depth=64)
        result = {}
        go     = Signal()

        def jesd(dut):
            yield dut.levels[0].eq(0)
            for _ in range(200):
                if (yield go):
                    break
                yield
            self.assertTrue((yield from wait_gen(dut, 1)))
            result["empty"] = yield dut.snapshot.packed[0:16]
            invalid = []
            for n in range(1, 8):
                invalid.append((yield dut.snapshot.packed[16*n:16*(n + 1)]))
            result["invalid"] = invalid

        def sys(dut):
            yield from arm_once(dut)
            yield go.eq(1)
            for _ in range(60):
                yield

        run_simulation(dut, {"jesd": jesd(dut), "sys": sys(dut)},
            clocks={"sys": 10, "jesd": 7})
        self.assertEqual(result["empty"], 0)
        self.assertTrue(all(v == dut.snapshot.invalid for v in result["invalid"]))

    def test_saturation_marker(self):
        # A level at/above the real FIFO depth is a bounded saturated state, not a wrapped value.
        depth  = 64
        dut    = SnapshotDUT(nlanes=1, depth=depth)
        result = {}
        go     = Signal()

        def jesd(dut):
            yield dut.levels[0].eq(depth)
            for _ in range(200):
                if (yield go):
                    break
                yield
            self.assertTrue((yield from wait_gen(dut, 1)))
            result["l0"] = yield dut.snapshot.packed[0:16]

        def sys(dut):
            yield from arm_once(dut)
            yield go.eq(1)
            for _ in range(60):
                yield

        run_simulation(dut, {"jesd": jesd(dut), "sys": sys(dut)},
            clocks={"sys": 10, "jesd": 7})
        self.assertEqual(result["l0"], dut.snapshot.saturated)
        self.assertNotEqual(dut.snapshot.saturated, dut.snapshot.invalid)

    def check_control(self, control_cls, core_cls, phy_cls, settings, cdw, with_jsync):
        phys = [phy_cls(n) for n in range(settings.nlanes)]
        core = core_cls(phys, settings, cdw)
        if with_jsync:
            core.register_jsync(Signal())
        core.register_jref(Signal())
        control = control_cls(core, with_skew_snapshot=True)
        control.get_fragment()
        nlanes  = len(core.skew_fifos)
        # Geometry: the cap register is built from these constants.
        self.assertEqual(nlanes, settings.nlanes)
        self.assertEqual(control.skew_snapshot.saturated, (1 << 16) - 2)
        self.assertEqual(control.skew_snapshot.invalid,   (1 << 16) - 1)
        for n in range(4):
            self.assertEqual(len(getattr(control.skew_snap_levels, f"level{n}").status), 32)
        # Unconfigured lanes of the packed snapshot are tied to the invalid marker.
        snapshot = control.skew_snapshot
        self.assertEqual(len(snapshot.packed), 16*8)
        return control

    def test_204b_control_csr(self):
        self.check_control(LiteJESD204BCoreControl, LiteJESD204BCoreRX,
            FakePHY204B, settings_204b(), 32, True)
        # A default build keeps the original, compact map (no snapshot registers).
        phys = [FakePHY204B(n) for n in range(2)]
        core = LiteJESD204BCoreRX(phys, settings_204b(), 32)
        core.register_jsync(Signal())
        core.register_jref(Signal())
        default = LiteJESD204BCoreControl(core)
        self.assertFalse(hasattr(default, "skew_snap_arm"))
        self.assertEqual([c.name for c in default.get_csrs()],
            ["control", "status", "stpl_enable", "stpl_errors", "lmfc"])

    def test_204c_control_csr(self):
        self.check_control(LiteJESD204CCoreControl, LiteJESD204CCoreRX,
            FakePHY204C, settings_204c(), 32, False)

    def test_snapshot_rx_only(self):
        # A TX core has no skew FIFOs: the option adds no snapshot CSRs on either flavour.
        from litejesd204.core import LiteJESD204BCoreTX
        from litejesd204.core_204c import LiteJESD204CCoreTX
        btx = LiteJESD204BCoreControl(LiteJESD204BCoreTX(
            [FakePHY204B(n) for n in range(2)], settings_204b(), 32), with_skew_snapshot=True)
        self.assertFalse(hasattr(btx, "skew_snap_arm"))
        ctx = LiteJESD204CCoreControl(LiteJESD204CCoreTX(
            [FakePHY204C(n) for n in range(2)], settings_204c(), 32), with_skew_snapshot=True)
        self.assertFalse(hasattr(ctx, "skew_snap_arm"))

    def test_control_csr_window_consistency(self):
        # End-to-end through the control CSRs: drive the FIFO levels in jesd, arm a capture from
        # sys, then every sys-visible word (generation + the four level words) describes the same
        # window; after the levels move and a second arm, the whole set updates together.
        dut     = ControlDUT(nlanes=2, depth=1024)
        ctrl    = dut.control
        invalid = ctrl.skew_snapshot.invalid
        proceed = Signal()  # sys -> jesd handshake between the two captures.
        windows = []

        def arm_and_read(dut, expected_gen):
            yield ctrl.skew_snap_arm.storage.eq(1)
            yield
            yield ctrl.skew_snap_arm.storage.eq(0)
            # Wait for the generation word to publish and be stable across the BusSynchronizer.
            last = None
            for _ in range(400):
                g = yield ctrl.skew_snap_gen.status
                if g == expected_gen and last == expected_gen:
                    break
                last = g
                yield
            self.assertEqual((yield ctrl.skew_snap_gen.status), expected_gen)
            words = []
            for n in range(4):
                words.append((yield getattr(ctrl.skew_snap_levels, f"level{n}").status))
            windows.append((expected_gen, words))

        def jesd(dut):
            # Deep-buffer levels that the compact 8-bit read collapses to the same value (1).
            yield dut.core.skew_fifos[0].level.eq(257)
            yield dut.core.skew_fifos[1].level.eq(513)
            # Wait until sys finished reading the first window, then move lane 1.
            for _ in range(2000):
                if (yield proceed):
                    break
                yield
            yield dut.core.skew_fifos[1].level.eq(519)
            for _ in range(600):
                yield

        def sys(dut):
            for _ in range(60):  # Let the jesd snapshot and the BusSynchronizers initialize.
                yield
            yield from arm_and_read(dut, 1)
            yield proceed.eq(1)
            for _ in range(60):  # Let the new level settle in jesd.
                yield
            yield from arm_and_read(dut, 2)

        run_simulation(dut, {"jesd": jesd(dut), "sys": sys(dut)},
            clocks={"sys": 10, "jesd": 7})

        def check_window(entry, expected_gen, level0, level1):
            gen, words = entry
            self.assertEqual(gen, expected_gen)
            self.assertEqual(words[0] & 0xffff, level0)
            self.assertEqual((words[0] >> 16) & 0xffff, level1)
            for n in range(1, 4):  # Unconfigured lanes carry the invalid marker in both halves.
                self.assertEqual(words[n] & 0xffff, invalid)
                self.assertEqual((words[n] >> 16) & 0xffff, invalid)

        check_window(windows[0], 1, 257, 513)
        check_window(windows[1], 2, 257, 519)
        # Markers exposed by the geometry match the snapshot module.
        self.assertEqual(ctrl.skew_snapshot.invalid, 0xffff)
        self.assertEqual(ctrl.skew_snapshot.saturated, 0xfffe)


if __name__ == "__main__":
    unittest.main()
