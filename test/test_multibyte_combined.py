#
# This file is part of LiteI2C.
#
# Copyright (c) 2026 LiteI2C Developers
# SPDX-License-Identifier: BSD-2-Clause

"""Acceptance tests for the combined two-prefix write + long read streaming contract.

The board scenario (case ``i2c-multibyte-combined``): a target receives two prefix bytes
(a register pointer) in one access, the controller issues a repeated START and reads more
than four samples from the same target. The PHY streams one ordered status record per 4-byte
word (and a terminal record for the remainder) inside the SAME wire transaction, applies
back-pressure by holding SCL at a word boundary when the RX stream is full, and a following
short read is always a separate wire transaction with its own attribution.
"""

import unittest

from migen import *
from migen.sim import run_simulation

from litei2c import LiteI2C
from litei2c.phy.generic import LiteI2CPHYCore

from i2c_target import I2CPads, I2CTarget, phy_stream, master_drain


# The simulated target powers up with mem[i] = (0xa1 + 0x11*i) & 0xff.
def pat(i):
    return (0xa1 + 0x11 * i) & 0xff


# Two prefix bytes 0x00, 0x01: the first sets the pointer to 0, the second writes
# mem[0] = 0x01 and advances the pointer to 1, so the following read starts at mem[1].
PREFIX2 = dict(addr=0x50, data=0x0001, len_tx=2)


def expected_after_prefix2(n):
    return bytes(pat(1 + i) for i in range(n))


HEADLINE_EVENTS = [
    "START", "ADDR 0x50 W", "WR 0x00", "WR 0x01",
    "START", "ADDR 0x50 R",
    "RD 0xb2 ACK", "RD 0xc3 ACK", "RD 0xd4 ACK", "RD 0xe5 ACK",
    "RD 0xf6 ACK", "RD 0x07 ACK", "RD 0x18 NACK", "STOP",
    "START", "ADDR 0x50 R", "RD 0x29 ACK", "RD 0x3a NACK", "STOP",
]


def reassemble(records, n):
    """Concatenate the ordered records of one transaction into its received byte string."""
    out = bytearray()
    intermediate = sum(1 for r in records if r["unfinished_rx"])
    for r in records:
        word = r["data"].to_bytes(4, "big")
        if r["unfinished_rx"]:
            out += word
        else:
            remainder = n - 4 * intermediate
            out += word[4 - remainder:]
    return bytes(out)


def run_phy_stream(elements, target_kwargs=None, freq=4e6):
    pads   = I2CPads()
    dut    = LiteI2CPHYCore(pads, clock_domain="sys", sys_clk_freq=freq)
    target = I2CTarget(pads, **(target_kwargs or {}))
    records = []
    run_simulation(dut, [phy_stream(dut, elements, records), target.generator()])
    return dut, target, records


class TestMultibyteCombined(unittest.TestCase):
    sys_clk_freq = 4e6  # 10 sys cycles per quarter SCL phase at 100 kHz.

    def records_for(self, records, index):
        return [r for ei, r in records if ei == index]

    def test_headline_long_read_then_short_read_is_isolated(self):
        # The exact bench scenario of the report: two prefix bytes, a 7-byte read, then a
        # 2-byte read that the old chunk hand-off merged into the first transaction.
        elements = [dict(PREFIX2, len_rx=7), dict(addr=0x50, len_rx=2)]
        _, target, records = run_phy_stream(elements)

        # Wire side: the 7-byte combined access completes with its own STOP and the short
        # read is a brand new START/ADDR/R transaction.
        self.assertEqual(target.event_names(), HEADLINE_EVENTS)
        self.assertEqual(target.event_names().count("START"), 3)
        self.assertEqual(target.event_names().count("STOP"), 2)

        long_records  = self.records_for(records, 0)
        short_records = self.records_for(records, 1)

        # First segment (four confirmed values) and the remainder each have explicit status.
        self.assertEqual(
            [(r["data"], r["unfinished_rx"], r["nack"], r["bus_error"]) for r in long_records],
            [(0xb2c3d4e5, 1, 0, 0), (0x00f60718, 0, 0, 0)])
        self.assertEqual(
            [(r["data"], r["unfinished_rx"], r["nack"], r["bus_error"]) for r in short_records],
            [(0x0000293a, 0, 0, 0)])

        # Record content reconstructs the true wire payload in order and attribution.
        self.assertEqual(reassemble(long_records, 7), expected_after_prefix2(7))
        # After the 7-byte read the pointer is at mem[8]; the short read really is 0x29 0x3a,
        # never the old transaction tail 0xf6 0x07 0x18.
        self.assertEqual(reassemble(short_records, 2), b"\x29\x3a")
        self.assertNotIn(b"\xf6\x07\x18", reassemble(short_records, 2))

    def test_length_matrix_last_ack_matches_report(self):
        # Below four, exactly four, and multiples of the 4-byte receipt width (plus odd
        # remainders): the last wire bit is the master's normal NACK and the terminal record
        # reports a clean completion with the matching bytes.
        for n in (1, 2, 3, 4, 5, 6, 7, 8, 12, 16):
            with self.subTest(n=n):
                _, target, records = run_phy_stream([dict(PREFIX2, len_rx=n)])
                expected_bytes = expected_after_prefix2(n)

                rd = [e for e in target.event_names() if e.startswith("RD ")]
                expected_rd = [
                    "RD 0x%02x %s" % (b, "NACK" if i == n - 1 else "ACK")
                    for i, b in enumerate(expected_bytes)]
                self.assertEqual(rd, expected_rd)

                rs = self.records_for(records, 0)
                self.assertEqual(len(rs), (n + 3) // 4)
                self.assertEqual(reassemble(rs, n), expected_bytes)
                for k, r in enumerate(rs[:-1]):
                    self.assertEqual(r["unfinished_rx"], 1)
                    self.assertEqual(r["nack"], 0)
                    self.assertEqual(r["bus_error"], 0)
                    self.assertEqual(r["data"],
                                     int.from_bytes(expected_bytes[4*k:4*k+4], "big"))
                terminal = rs[-1]
                self.assertEqual(terminal["unfinished_rx"], 0)
                self.assertEqual(terminal["nack"], 0)
                self.assertEqual(terminal["bus_error"], 0)

    def test_master_csr_drain_stream_across_fifo_depths(self):
        # Same scenario through LiteI2C + LiteI2CMaster CSRs (the real software path), with
        # the narrow default FIFO depth and deeper configurations.
        transfers = [dict(PREFIX2, len_rx=7), dict(addr=0x50, len_rx=2)]
        for depth in (1, 2, 8):
            with self.subTest(rx_fifo_depth=depth):
                pads   = I2CPads()
                dut    = LiteI2C(self.sys_clk_freq, pads=pads,
                                 i2c_master_tx_fifo_depth=depth,
                                 i2c_master_rx_fifo_depth=depth)
                target = I2CTarget(pads)
                records = []
                run_simulation(dut, [
                    master_drain(dut.master, transfers, records),
                    target.generator(),
                ])
                self.assertEqual(target.event_names(), HEADLINE_EVENTS)
                long_records  = self.records_for(records, 0)
                short_records = self.records_for(records, 1)
                self.assertEqual(reassemble(long_records, 7), expected_after_prefix2(7))
                self.assertEqual(reassemble(short_records, 2), b"\x29\x3a")
                self.assertTrue(all(r["nack"] == 0 and r["bus_error"] == 0 for _, r in records))
                # Buffer capacity is the configured FIFO depth, not the transfer length.
                self.assertEqual(dut.master.rx_fifo.depth, depth)
                self.assertEqual(dut.master.tx_fifo.depth, depth)

    def test_pause_at_word_boundary_keeps_order_and_front_available(self):
        # Depth-1 RX FIFO, 12-byte read, consumer stops reading after issuing the request:
        # the first confirmed word stays readable in the FIFO while the PHY flow-controls at
        # the second word boundary with SCL held low; draining afterwards delivers all 12
        # bytes in order over one uninterrupted wire transaction.
        pads = I2CPads()
        dut  = LiteI2C(self.sys_clk_freq, pads=pads,
                       i2c_master_tx_fifo_depth=1, i2c_master_rx_fifo_depth=1)
        target = I2CTarget(pads)
        park = Signal()
        dut.comb += park.eq(dut.phy.fsm.ongoing("RX-WORD"))
        observed = {}
        records = []

        def slow_pause_driver():
            m = dut.master
            status = m._status.fields
            yield m._active.storage.eq(1)
            yield
            el = dict(PREFIX2, len_rx=12)
            for name in ["len_tx", "len_rx", "recover"]:
                yield getattr(m._settings.fields, name).eq(el.get(name, 0))
            yield m._addr.storage.eq(0x50)
            while not (yield status.tx_ready):
                yield
            yield m._rxtx.r.eq(0x0001)
            yield m._rxtx.re.eq(1)
            yield
            yield m._rxtx.re.eq(0)

            # Wait for the sustained back-pressure park: RX-WORD presenting the second word
            # while the FIFO head holds the first word (rx_unfinished=1).
            for _ in range(40000):
                yield
                if (yield park) and (yield status.rx_unfinished):
                    observed["saw_park"] = True
                    observed["head_data"] = yield m._rxtx.w
                    observed["rx_ready"] = yield status.rx_ready
                    held = 0
                    for _ in range(64):
                        yield
                        if (yield park):
                            held += 1
                    observed["park_held_cycles"] = held
                    break
            else:
                observed["saw_park"] = False

            # Drain the stream in order.
            while True:
                waited = 0
                while not (yield status.rx_ready):
                    yield
                    waited += 1
                    if waited > 200000:
                        raise TimeoutError("drain stalled")
                rec = dict(
                    data          = (yield m._rxtx.w),
                    nack          = (yield status.nack),
                    bus_error     = (yield status.bus_error),
                    unfinished_tx = (yield status.tx_unfinished),
                    unfinished_rx = (yield status.rx_unfinished),
                )
                records.append(rec)
                yield m._rxtx.we.eq(1)
                yield
                yield m._rxtx.we.eq(0)
                yield
                if not rec["unfinished_rx"]:
                    break
            yield m._active.storage.eq(0)
            for _ in range(256):
                yield

        run_simulation(dut, [slow_pause_driver(), target.generator()])

        self.assertTrue(observed.get("saw_park"), "PHY never paused at the RX word boundary")
        self.assertGreater(observed.get("park_held_cycles", 0), 32)
        # The already confirmed first segment was still obtainable while paused.
        self.assertEqual(observed["head_data"], 0xb2c3d4e5)
        self.assertEqual(observed["rx_ready"], 1)
        self.assertEqual(reassemble(records, 12), expected_after_prefix2(12))
        # No extra START inside the long access: initial START + one repeated START only.
        self.assertEqual(target.event_names().count("START"), 2)
        rd_bytes = [int(e.split()[1], 16) for e in target.event_names() if e.startswith("RD ")]
        self.assertEqual(rd_bytes, list(expected_after_prefix2(12)))

    def test_queued_requests_keep_identity_in_finite_capacity(self):
        # Two non-conflicting requests queued in a deep TX FIFO before the consumer drains:
        # the second accepted read must not receive the first transaction's tail.
        pads = I2CPads()
        dut  = LiteI2C(self.sys_clk_freq, pads=pads,
                       i2c_master_tx_fifo_depth=8, i2c_master_rx_fifo_depth=8)
        target = I2CTarget(pads)
        status = dut.master._status.fields
        records = []

        def queue_and_drain():
            m = dut.master
            yield m._active.storage.eq(1)
            yield
            for el in (dict(PREFIX2, len_rx=7), dict(addr=0x50, len_rx=2)):
                for name in ["len_tx", "len_rx", "recover"]:
                    yield getattr(m._settings.fields, name).eq(el.get(name, 0))
                yield m._addr.storage.eq(el["addr"])
                while not (yield status.tx_ready):
                    yield
                yield m._rxtx.r.eq(el.get("data", 0))
                yield m._rxtx.re.eq(1)
                yield
                yield m._rxtx.re.eq(0)
            for _ in range(3):
                waited = 0
                while not (yield status.rx_ready):
                    yield
                    waited += 1
                    if waited > 200000:
                        raise TimeoutError("queued drain stalled")
                records.append(dict(
                    data=(yield m._rxtx.w),
                    urx=(yield status.rx_unfinished),
                    nack=(yield status.nack)))
                yield m._rxtx.we.eq(1)
                yield
                yield m._rxtx.we.eq(0)
                yield
            yield m._active.storage.eq(0)
            for _ in range(256):
                yield

        run_simulation(dut, [queue_and_drain(), target.generator()])
        self.assertEqual(target.event_names(), HEADLINE_EVENTS)
        self.assertEqual([r["data"] for r in records],
                         [0xb2c3d4e5, 0x00f60718, 0x0000293a])
        self.assertEqual([r["urx"] for r in records], [1, 0, 0])
        self.assertTrue(all(r["nack"] == 0 for r in records))

    def test_address_rejected_is_error_and_starts_no_read(self):
        _, target, records = run_phy_stream(
            [dict(addr=0x51, data=0x0001, len_tx=2, len_rx=7)])
        self.assertEqual(target.event_names(), ["START", "ADDR 0x51 W", "STOP"])
        self.assertEqual(len(records), 1)
        _, r = records[0]
        self.assertEqual((r["nack"], r["bus_error"], r["unfinished_rx"]), (1, 0, 0))

    def test_prefix_byte_nack_aborts_before_repeated_read(self):
        # The target rejects the second prefix byte: the pointer is never accepted, so no
        # repeated START / read may follow and the record reports the error range.
        _, target, records = run_phy_stream(
            [dict(PREFIX2, len_rx=7)], target_kwargs=dict(nack_write_at=1))
        self.assertEqual(target.event_names(),
                         ["START", "ADDR 0x50 W", "WR 0x00", "WR 0x01", "STOP"])
        self.assertEqual(target.event_names().count("START"), 1)
        self.assertFalse(any(e.startswith("RD ") for e in target.event_names()))
        _, r = records[0]
        self.assertEqual((r["nack"], r["bus_error"]), (1, 0))

    def test_clock_stretching_long_read_completes_in_normal_range(self):
        # The target extends SCL after every frame: the serial byte order and records are
        # unchanged and the status stays normal (no error).
        _, target, records = run_phy_stream(
            [dict(PREFIX2, len_rx=8)], target_kwargs=dict(stretch=25))
        expected = expected_after_prefix2(8)
        rs = self.records_for(records, 0)
        self.assertEqual(reassemble(rs, 8), expected)
        self.assertTrue(all(r["nack"] == 0 and r["bus_error"] == 0 for r in rs))
        rd_bytes = [int(e.split()[1], 16) for e in target.event_names() if e.startswith("RD ")]
        self.assertEqual(rd_bytes, list(expected))
        # The injected stretching actually lengthens at least one SCL-low interval
        # (nominal low is two clkgen phases = 20 sys cycles at this frequency).
        trace = target.trace
        falls = [c for (c, scl, _), (_, pscl, _) in zip(trace[1:], trace)
                 if scl == 0 and pscl == 1]
        rises = [c for (c, scl, _), (_, pscl, _) in zip(trace[1:], trace)
                 if scl == 1 and pscl == 0]
        low_intervals = [next(r for r in rises if r > f) - f for f in falls
                         if any(r > f for r in rises)]
        self.assertGreater(max(low_intervals), 20)

    def test_target_withholding_remainder_keeps_front_record_waiting(self):
        # The target stalls SCL after the first four read bytes (much longer than the sim
        # window): the confirmed first word is delivered as an intermediate record and no
        # terminal/completion record is observed while the remainder is withheld.
        pads = I2CPads()
        dut  = LiteI2CPHYCore(pads, clock_domain="sys", sys_clk_freq=self.sys_clk_freq)
        target = I2CTarget(pads, stall_read_at=4, stall_read_cycles=100000)
        records = []

        def bounded_driver():
            yield dut.active.eq(1)
            yield dut.source.ready.eq(1)
            yield dut.sink.data.eq(0x0001)
            yield dut.sink.addr.eq(0x50)
            yield dut.sink.len_tx.eq(2)
            yield dut.sink.len_rx.eq(8)
            yield dut.sink.recover.eq(0)
            yield dut.sink.valid.eq(1)
            for _ in range(12000):
                yield
                if (yield dut.source.valid):
                    records.append(dict(
                        data=(yield dut.source.data),
                        nack=(yield dut.source.nack),
                        bus_error=(yield dut.source.bus_error),
                        unfinished_rx=(yield dut.source.unfinished_rx)))
            yield dut.sink.valid.eq(0)

        run_simulation(dut, [bounded_driver(), target.generator()])
        words = {(r["data"], r["unfinished_rx"]) for r in records}
        self.assertIn((0xb2c3d4e5, 1), words)
        self.assertFalse(any(r["unfinished_rx"] == 0 for r in records))

    def test_repeated_runs_give_identical_attribution(self):
        # Same conditions repeated: the bench can confirm which boundary each real datum was
        # received at, run after run.
        for _ in range(3):
            _, target, records = run_phy_stream([
                dict(PREFIX2, len_rx=7), dict(addr=0x50, len_rx=2)])
            self.assertEqual(target.event_names(), HEADLINE_EVENTS)
            self.assertEqual(
                [r["data"] for _, r in records],
                [0xb2c3d4e5, 0x00f60718, 0x0000293a])

    def test_streaming_keeps_standard_mode_timing(self):
        # The word-boundary flow control only extends SCL-low at a back-pressure boundary;
        # with a ready stream the configured 100 kHz cadence and the UM10204 minimums are
        # preserved for an 8-byte combined read at 16 MHz.
        sys_clk_freq = 16e6
        pads = I2CPads()
        dut  = LiteI2CPHYCore(pads, clock_domain="sys", sys_clk_freq=sys_clk_freq)
        target = I2CTarget(pads)
        records = []
        run_simulation(dut, [
            phy_stream(dut, [dict(PREFIX2, len_rx=8)], records), target.generator()])

        trace = target.trace
        rises = [c for (c, scl, _), (_, pscl, _) in zip(trace[1:], trace) if scl and not pscl]
        falls = [c for (c, scl, _), (_, pscl, _) in zip(trace[1:], trace) if not scl and pscl]
        t_low = [min(r for r in rises if r > f) - f for f in falls
                 if any(r > f for r in rises)]
        t_high = []
        for r in rises:
            later = [f for f in falls if f > r]
            if later:
                t_high.append(later[0] - r)
        # Standard-mode minimums at 16 MHz: tLOW 4.7 us = 75.2 cycles, tHIGH 4.0 us = 64 cycles.
        self.assertGreaterEqual(min(t_low) / sys_clk_freq, 4.7e-6 - 1e-12)
        self.assertGreaterEqual(min(t_high) / sys_clk_freq, 4.0e-6 - 1e-12)
        # No SCL period is shorter than the 100 kHz nominal (40 cycles per quarter phase model).
        periods = [b - a for a, b in zip(rises, rises[1:])]
        self.assertGreaterEqual(min(periods) / sys_clk_freq, 1 / 100e3 - 1e-12)
        # The stream still delivered all eight bytes in order.
        rs = self.records_for(records, 0)
        self.assertEqual(reassemble(rs, 8), expected_after_prefix2(8))


if __name__ == "__main__":
    unittest.main()
