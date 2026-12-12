#
# This file is part of LiteDRAM.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

import os
import random
import unittest

from migen import *

from litedram.core.ecc import LiteDRAMDFIECC, ecc_phy_settings, ECC_LATENCY

# The ECC is per phase and per 72-bit beat within a phase (2 beats on a 144-bit DFI phase): a
# single phase covers the mechanism, including the beat interleaving, and keeps the simulation
# short. The 4-phase configuration (DDR3/DDR4 PHYs) runs the same checks on every phase and is
# only enabled with LITEDRAM_TEST_FULL=1.
LITEDRAM_TEST_FULL = os.environ.get("LITEDRAM_TEST_FULL", "0") == "1"


class TestDFIECC(unittest.TestCase):
    nphases = 1

    def run_loopback(self, flips, enable=1, n=72, seed=0, read_bits=()):
        """Write random 128-bit phase data (2 beats of 64 bits) on every phase for `n` cycles,
        loop the PHY-side write data back as read data with `flips(beat_index) -> [bit, ...]`
        raw bits inverted (0-143 of the phase: beat 0 on 0-71, beat 1 on 72-143), check the
        decoded data. `n` is at least 72 so that every bit position of a phase is reached by
        the flips of the single-phase configuration."""
        rng   = random.Random(seed)
        nph   = self.nphases
        dut   = LiteDRAMDFIECC(addressbits=15, bankbits=3, nranks=1, phy_dfi_databits=144, nphases=nph)
        sent  = []
        got   = []

        def loopback():
            # PHY side: read data = write data (+ flips), valid when written.
            k = 0
            for _ in range(n + 8):
                for i, (s, m) in enumerate(zip(dut.slave.phases, dut.master.phases)):
                    raw = (yield m.wrdata)
                    for b in flips(k):
                        raw ^= 1 << b
                    yield m.rddata.eq(raw)
                    yield m.rddata_valid.eq((yield s.wrdata_en))
                    k += 1
                yield

        def stim():
            yield dut.enable.storage.eq(enable)
            for t in range(n):
                for s in dut.slave.phases:
                    data = rng.getrandbits(128)
                    sent.append(data)
                    yield s.wrdata.eq(data)
                    yield s.wrdata_en.eq(1)
                yield
            for s in dut.slave.phases:
                yield s.wrdata_en.eq(0)
            for _ in range(8):
                yield

        def check():
            for _ in range(n + 8):
                for s in dut.slave.phases:
                    if (yield s.rddata_valid):
                        got.append((yield s.rddata))
                yield

        cnts = {}
        def read_counters():
            for _ in range(n + 12):
                yield
            for i in read_bits:
                yield dut.bitsel.storage.eq(i)
                yield; yield; yield
                cnts[i] = (yield dut.bitcnt.status)

        run_simulation(dut, [stim(), loopback(), check(), read_counters()])
        return (sent, got, dut, cnts) if read_bits else (sent, got, dut)

    def test_clean(self):
        sent, got, _ = self.run_loopback(lambda k: [])
        self.assertEqual(got[:len(sent)], sent)

    def test_single_bit_corrected(self):
        # One flipped bit per beat (data or ECC lane, both 72-bit beats of the phase).
        sent, got, _ = self.run_loopback(lambda k: [k % 72, 72 + (7*k) % 72])
        self.assertEqual(got[:len(sent)], sent)

    def test_single_bit_not_corrected_when_disabled(self):
        sent, got, _ = self.run_loopback(lambda k: [k % 64], enable=0)
        self.assertNotEqual(got[:len(sent)], sent)

    def test_bit_stats(self):
        # One flipped DQ (bit 21) on every beat: its counter counts, its neighbours stay at 0.
        sent, got, _, cnts = self.run_loopback(lambda k: [21], n=16, read_bits=[20, 21, 22])
        self.assertEqual(got[:len(sent)], sent)
        self.assertEqual(cnts[20], 0)
        self.assertGreater(cnts[21], 0)
        self.assertEqual(cnts[22], 0)

    def test_bit_stats_option(self):
        # with_bit_stats builds the per-DQ counters and their CSRs (bitsel/bitcnt), nothing else;
        # with_read_status builds the per-phase read status FIFOs and their rd* CSRs, nothing else.
        def csr_names(with_bit_stats, with_read_status):
            dut = LiteDRAMDFIECC(addressbits=15, bankbits=3, nranks=1, phy_dfi_databits=144, nphases=4,
                with_bit_stats=with_bit_stats, with_read_status=with_read_status)
            return {csr.name for csr in dut.get_csrs()}
        base = {"enable", "clear", "sec", "ded"}
        self.assertEqual(csr_names(True,  True),  base | {"bitsel", "bitcnt"} |
            {"rdsel", "rdpop", "rdlevel", "rddata"})
        self.assertEqual(csr_names(False, True),  base | {"rdsel", "rdpop", "rdlevel", "rddata"})
        self.assertEqual(csr_names(True,  False), base | {"bitsel", "bitcnt"})
        self.assertEqual(csr_names(False, False), base)

    def test_read_status_option(self):
        # The read status FIFOs exist only with with_read_status (one per phase).
        dut = LiteDRAMDFIECC(addressbits=15, bankbits=3, nranks=1, phy_dfi_databits=144, nphases=4)
        self.assertEqual(len(dut.read_fifos), 4)
        dut = LiteDRAMDFIECC(addressbits=15, bankbits=3, nranks=1, phy_dfi_databits=144, nphases=4,
            with_read_status=False)
        self.assertFalse(hasattr(dut, "read_fifos"))

    def test_core_option(self):
        # LiteDRAMCore(with_ecc=True) builds the per-DQ counters only with with_ecc_bit_stats (off by
        # default); the option is accepted (and ignored) without the ECC.
        from litedram.core import LiteDRAMCore
        from litedram.modules import MT41K128M16
        from litedram.phy import dfi
        from litedram.phy.model import get_sdram_phy_settings

        module = MT41K128M16(100e6, "1:4")

        class PHY: # What LiteDRAMCore uses of a PHY: its settings and DFI (72-bit DDR3 channel, 1:4).
            def __init__(self):
                self.settings = get_sdram_phy_settings("DDR3", 72, 100e6)
                self.dfi      = dfi.Interface(module.geom_settings.addressbits, module.geom_settings.bankbits,
                    self.settings.nranks, self.settings.dfi_databits, self.settings.nphases)

        def core(**kwargs):
            return LiteDRAMCore(PHY(), module.geom_settings, module.timing_settings, 100e6, **kwargs)

        def ecc_csrs(**kwargs):
            return {csr.name for csr in core(with_ecc=True, **kwargs).ecc.get_csrs()}

        self.assertNotIn("bitsel", ecc_csrs())
        self.assertNotIn("bitsel", ecc_csrs(with_ecc_bit_stats=False))
        self.assertIn("bitsel",    ecc_csrs(with_ecc_bit_stats=True))
        self.assertFalse(hasattr(core(with_ecc_bit_stats=True), "ecc"))

    def test_double_bit_detected(self):
        sent, got, _ = self.run_loopback(lambda k: [3, 17])
        self.assertNotEqual(got[:len(sent)], sent)

    # Read status FIFO -----------------------------------------------------------------------------

    # Entry packing of the hardware layout: id(32), data(128), sec, ded, enable (MSB order).
    @staticmethod
    def _unpack(v):
        return (v & 0xffffffff, (v >> 32) & ((1 << 128) - 1),
            (v >> 160) & 1, (v >> 161) & 1, (v >> 162) & 1)

    def run_read_status(self, schedule, *, depth=8, enable_schedule=None, drain="csr",
        read_counters=False):
        """Drive sparse reads and return the per-phase entries of the read status FIFOs.

        `schedule` is a list of cycles; each cycle is a list over the phases of either None (no new
        read data on that phase this cycle) or (data128, flips), where `flips` are the raw bits
        inverted in the loopback (0-143 of the phase). The PHY loops the write data back with the
        ECC registering its decode (one cycle). `drain` reads the FIFOs back in the same simulation
        (migen resets state between simulations): "csr" pops through the rdsel/rdpop/rdlevel/rddata
        CSRs (the software path), None leaves them full and only observes the FIFO levels.
        `enable_schedule(cycle) -> 0/1` changes the correction enable during the run.

        Returns (dut, entries, counters): `entries[phase]` is the list of (id, data, sec, ded,
        enable) records popped from each phase FIFO, oldest first (empty when not draining);
        `counters` holds the sampled levels/counters when requested."""
        nph = self.nphases
        dut = LiteDRAMDFIECC(addressbits=15, bankbits=3, nranks=1, phy_dfi_databits=144,
            nphases=nph, read_depth=depth)
        seen      = [[] for _ in range(nph)]  # Records the status stage commits, in FIFO order.
        entries   = [[] for _ in range(nph)]  # What the CSRs deliver.
        counters  = {}
        # Build a linear edge schedule so each read fully completes (write edge, then its looped-back
        # read edge) before the next starts, avoiding any overlap of write and read on the DFI.
        flat = []
        for cyc in schedule:
            flat.append(("write", cyc))
            flat.append(("read",  cyc))
        ncyc = len(flat) + 4

        def drive():
            # One generator, one clock edge per outer iteration (the bare yield; `yield` reads of
            # combinational signals do not advance the clock). The correction enable is applied on the
            # read edge, where the decoder actually samples it.
            if enable_schedule is None:
                yield dut.enable.storage.eq(1)
            read_index = 0
            for t in range(ncyc):
                kind = flat[t][0] if t < len(flat) else None
                cyc  = list(flat[t][1]) if t < len(flat) else []
                cyc += [None]*(nph - len(cyc))       # Pad missing phases with "no read".
                if kind == "read" and enable_schedule is not None:
                    yield dut.enable.storage.eq(enable_schedule(read_index))
                    read_index += 1
                for i, (s, m) in enumerate(zip(dut.slave.phases, dut.master.phases)):
                    item = cyc[i] if kind is not None else None
                    if kind == "write" and item is not None:
                        yield s.wrdata_en.eq(1)
                        yield s.wrdata.eq(item[0])
                    else:
                        yield s.wrdata_en.eq(0)
                    if kind == "read" and item is not None:
                        raw = (yield m.wrdata)       # Stable codeword from the write edge.
                        for b in item[1]:
                            raw ^= 1 << b
                        yield m.rddata.eq(raw)
                        yield m.rddata_valid.eq(1)
                    else:
                        yield m.rddata_valid.eq(0)
                yield

        def sample():
            # Every coherent record the status stage commits to its phase FIFO (`we`), in order. The
            # record's data is the corrected read and its flags/enable/id describe that same read; the
            # individual tests check those fields against the schedule directly.
            for t in range(ncyc):
                for pi, s in enumerate(dut.slave.phases):
                    fifo = dut.read_fifos[pi]
                    if (yield fifo.we):
                        seen[pi].append(self._unpack((yield fifo.din)))
                yield

        def pop_selected():
            # One CSR pop takes two clock edges: rdpop=1 (registered), then rdpop=0 (head consumed).
            yield dut.rdpop.re.eq(1)
            yield
            yield dut.rdpop.re.eq(0)
            yield

        def drain_csr():
            # Let the traffic finish (ncyc edges), then drain each phase through the CSRs.
            for _ in range(ncyc):
                yield
            for pi in range(nph):
                yield dut.rdsel.storage.eq(pi)
                yield                               # The combinational phase mux settles.
                for _ in range(depth + 2):
                    if (yield dut.rdlevel.status):
                        entries[pi].append(self._unpack((yield dut.rddata.status)))
                        yield from pop_selected()
                    else:
                        yield
            for pi, fifo in enumerate(dut.read_fifos):
                self.assertEqual((yield fifo.level), 0)

        def observe_level():
            for _ in range(ncyc):
                yield
            counters["levels"] = []
            for f in dut.read_fifos:
                counters["levels"].append((yield f.level))

        def observe_counters():
            for _ in range(ncyc):
                yield
            counters["sec"] = (yield dut.sec.status)
            counters["ded"] = (yield dut.ded.status)

        procs = [drive(), sample()]
        if drain == "csr":
            procs.append(drain_csr())
        elif drain is None:
            procs.append(observe_level())
        else:
            raise ValueError(drain)
        if read_counters:
            procs.append(observe_counters())
        run_simulation(dut, procs)

        # The CSR entries must match, one for one and in order, the records the stage committed.
        for pi in range(nph):
            self.assertEqual(seen[pi], entries[pi])
        return dut, entries, (counters if (read_counters or drain is None) else None)

    def test_read_status_matches_data_and_flags(self):
        # One clean read and one corrected single-bit read on the only phase: the FIFO keeps both,
        # in order, with the decoded data and the sec flag on exactly the corrected entry.
        schedule = [[(0x112233445566778899aabbccddeeff00, [])],
                    [(0x0123456789abcdeffedcba9876543210, [21])]]
        _, entries, _ = self.run_read_status(schedule)
        self.assertEqual(len(entries[0]), 2)
        id0, data0, sec0, ded0, en0 = entries[0][0]
        id1, data1, sec1, ded1, en1 = entries[0][1]
        self.assertEqual((id0, id1), (0, 1))                 # Per-phase read sequence.
        self.assertEqual(data0, 0x112233445566778899aabbccddeeff00)
        self.assertEqual(data1, 0x0123456789abcdeffedcba9876543210) # Corrected data, not the raw flip.
        self.assertEqual((sec0, ded0), (0, 0))
        self.assertEqual((sec1, ded1), (1, 0))
        self.assertEqual((en0, en1), (1, 1))

    def test_read_status_ded_and_disabled(self):
        # A double-bit error flags ded with no correction; with correction off, the raw data passes
        # through and neither flag is set, while the entry records enable=0 for that actual read.
        schedule = [[(0xaaaaaaaaaaaaaaaabbbbbbbbbbbbbbbb, [3, 17])],
                    [(0xccccccccccccccccdddddddddddddddd, [5])]]
        _, entries, _ = self.run_read_status(schedule, enable_schedule=lambda t: int(t == 0))
        id0, data0, sec0, ded0, en0 = entries[0][0]
        id1, data1, sec1, ded1, en1 = entries[0][1]
        self.assertEqual((sec0, ded0, en0), (0, 1, 1))      # DED while enabled.
        self.assertNotEqual(data0, 0xaaaaaaaaaaaaaaaabbbbbbbbbbbbbbbb)
        self.assertEqual((sec1, ded1, en1), (0, 0, 0))      # Disabled: flags off, state recorded.
        self.assertNotEqual(data1, 0xccccccccccccccccdddddddddddddddd)

    def test_read_status_enable_change_keeps_old_reads(self):
        # Toggling enable after reads are accepted must not rewrite their entries: the first two
        # reads (enabled, one corrected) stay flagged after enable goes low for later reads.
        schedule = [[(0x000102030405060708090a0b0c0d0e0f, [9])],
                    [(0x101112131415161718191a1b1c1d1e1f, [])],
                    [(0x202122232425262728292a2b2c2d2e2f, [9])]]
        _, entries, _ = self.run_read_status(schedule, enable_schedule=lambda t: int(t < 2))
        flags = [(e[2], e[3], e[4]) for e in entries[0]]
        self.assertEqual(flags, [(1, 0, 1), (0, 0, 1), (0, 0, 0)])

    def test_read_status_no_carryover_on_idle_phase(self):
        # A corrected read followed by idle cycles: no new entries appear, the flags are not reused.
        schedule = [[(0x55555555555555556666666666666666, [21])]] + [[None]]*5
        _, entries, _ = self.run_read_status(schedule)
        self.assertEqual(len(entries[0]), 1)
        self.assertEqual(entries[0][0][0], 0)               # Id still 0 after the long wait.
        self.assertEqual((entries[0][0][2], entries[0][0][3]), (1, 0))

    def test_read_status_independent_ids_same_counts(self):
        # Two reads that produce identical global counts are still two distinct entries with their
        # own ids and data, so each accepted read can be located without the global counters. The
        # global sec/ded counters keep their old meaning alongside the per-read status.
        schedule = [[(0x01010101010101010202020202020202, [21])],
                    [(0x03030303030303030404040404040404, [21])]]
        _, entries, cnts = self.run_read_status(schedule, read_counters=True)
        self.assertEqual([e[0] for e in entries[0]], [0, 1])     # Distinct per-phase read ids.
        self.assertNotEqual(entries[0][0][1], entries[0][1][1])  # Distinct data.
        self.assertEqual((entries[0][0][2], entries[0][1][2]), (1, 1))
        self.assertEqual((cnts["sec"], cnts["ded"]), (2, 0))     # Old cumulative counters still work.

    def test_read_status_bounded_by_pending_reads(self):
        # A long idle wait does not grow the FIFO: only actual read phases push. Under back-to-back
        # reads past its depth the FIFO saturates at exactly `depth` pending entries (a full FIFO
        # accepts nothing more) and keeps the oldest `depth` reads, in order with their real ids.
        depth  = 4
        nreads = depth + 3
        idle   = 6
        dut = LiteDRAMDFIECC(addressbits=15, bankbits=3, nranks=1, phy_dfi_databits=144,
            nphases=self.nphases, read_depth=depth)
        levels, popped = [], []

        def drive():
            # Alternate write and read edges (the same non-overlapping timing as run_read_status),
            # then hold the DFI idle for a long wait.
            for t in range(nreads):
                for s, m in zip(dut.slave.phases, dut.master.phases):
                    yield s.wrdata.eq(0x1000 + t)
                    yield s.wrdata_en.eq(1)
                yield
                for s, m in zip(dut.slave.phases, dut.master.phases):
                    yield s.wrdata_en.eq(0)
                    yield m.rddata.eq((yield m.wrdata))
                    yield m.rddata_valid.eq(1)
                yield
            for _ in range(idle):
                for s, m in zip(dut.slave.phases, dut.master.phases):
                    yield m.rddata_valid.eq(0)
                yield

        def watch_and_drain():
            for _ in range(2*nreads + idle):
                levels.append((yield dut.read_fifos[0].level))
                yield
            # After the idle wait the level is still capped: the wait added no entries.
            self.assertEqual(levels[-1], depth)
            self.assertEqual(max(levels), depth)
            # Drain through the software CSR path (fifo.re is owned by the rdpop logic).
            yield dut.rdsel.storage.eq(0)
            yield
            while (yield dut.rdlevel.status):
                popped.append((yield dut.rddata.status) & 0xffffffff)
                yield dut.rdpop.re.eq(1)
                yield
                yield dut.rdpop.re.eq(0)
                yield
            self.assertEqual((yield dut.read_fifos[0].level), 0)

        run_simulation(dut, [drive(), watch_and_drain()])
        # A full FIFO drops the overflowing reads, so the surviving entries are the oldest `depth`
        # reads, popped oldest first and still carrying their per-phase sequence ids.
        self.assertEqual(popped, list(range(depth)))

    def test_read_status_csr_drain(self):
        # Pop every entry through the CSRs (rdsel/rdlevel/rddata/rdpop): data, flags and ids match
        # the FIFO contents, phase by phase, and every FIFO ends empty.
        schedule = [[(0xaaa0, [21])], [(0xbbb1, [])], [(0xccc2, [3, 17])]]
        _, entries, _ = self.run_read_status(schedule, drain="csr")
        self.assertEqual([e[2:4] for e in entries[0]], [(1, 0), (0, 0), (0, 1)])


@unittest.skipUnless(LITEDRAM_TEST_FULL, "4-phase DFI ECC configuration, set LITEDRAM_TEST_FULL=1 to run it")
class TestDFIECC4Phases(TestDFIECC):
    # Same checks on a 4-phase DFI (DDR3/DDR4 PHYs): the flips walk the phases, each phase gets
    # a bit position every 4 beats.
    nphases = 4


class TestDFIECCSettings(unittest.TestCase):
    def test_settings(self):
        class S: pass
        s = S()
        s.databits, s.dfi_databits, s.read_latency = 72, 144, 7
        e = ecc_phy_settings(s)
        self.assertEqual((e.databits, e.dfi_databits, e.read_latency), (64, 128, 7 + ECC_LATENCY))
        self.assertEqual((e.ecc_databits, e.ecc_dfi_databits), (72, 144))


if __name__ == "__main__":
    unittest.main()
