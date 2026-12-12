#
# This file is part of LiteEth.
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

import unittest

from litex.gen import *
from litex.gen.sim import *

from litex.soc.interconnect import stream

from liteeth.common import eth_phy_description
from liteeth.mac.core import LiteEthMACCDC, LiteEthMACCore


class CDCDUT(LiteXModule):
    def __init__(self, cd_from, cd_to):
        self.cd_sys = ClockDomain("sys")
        self.cd_eth = ClockDomain("eth")
        self.cdc    = LiteEthMACCDC([("data", 8)], cd_from=cd_from, cd_to=cd_to, depth=8, buffered=False)


class TestMACCDC(unittest.TestCase):
    def check_one_sided_reset(self, cd_from, cd_to, cd_reset):
        """Reset one side only and check no stale word leaks and new words go through."""
        dut      = CDCDUT(cd_from, cd_to)
        received = []
        state    = dict(writes_done=False, reset_done=False)

        def write(datas):
            for data in datas:
                yield dut.cdc.sink.valid.eq(1)
                yield dut.cdc.sink.data.eq(data)
                yield
                while not (yield dut.cdc.sink.ready):
                    yield
            yield dut.cdc.sink.valid.eq(0)

        def wait(cycles):
            for _ in range(cycles):
                yield

        def writer():
            yield from wait(8)
            yield from write([0x10, 0x11, 0x12, 0x13, 0x14])
            yield from wait(64)
            state["writes_done"] = True
            while not state["reset_done"]:
                yield
            yield from wait(64)
            yield from write([0x20, 0x21, 0x22])
            yield from wait(64)

        def resetter():
            while not state["writes_done"]:
                yield
            cd = getattr(dut, f"cd_{cd_reset}")
            yield cd.rst.eq(1)
            yield from wait(8)
            yield cd.rst.eq(0)
            state["reset_done"] = True
            yield from wait(256)

        def reader():
            yield "passive"
            yield dut.cdc.source.ready.eq(1)
            while True:
                if (yield dut.cdc.source.valid):
                    received.append((yield dut.cdc.source.data))
                yield

        generators = {
            cd_from : [writer()],
            cd_to   : [reader()],
        }
        generators.setdefault(cd_reset, []).append(resetter())
        run_simulation(dut, generators, clocks={"sys": 10, "eth": 8})

        self.assertEqual(received, [0x10, 0x11, 0x12, 0x13, 0x14, 0x20, 0x21, 0x22])

    def test_tx_sys_reset(self):
        # SoC reboot: sys (write side) reset, eth (read side) kept running.
        self.check_one_sided_reset(cd_from="sys", cd_to="eth", cd_reset="sys")

    def test_tx_eth_reset(self):
        # PHY restart: eth (read side) reset, sys (write side) kept running.
        self.check_one_sided_reset(cd_from="sys", cd_to="eth", cd_reset="eth")

    def test_rx_eth_reset(self):
        # PHY restart: eth (write side) reset, sys (read side) kept running.
        self.check_one_sided_reset(cd_from="eth", cd_to="sys", cd_reset="eth")

    def test_rx_sys_reset(self):
        # SoC reboot: sys (read side) reset, eth (write side) kept running.
        self.check_one_sided_reset(cd_from="eth", cd_to="sys", cd_reset="sys")


class TestMACCDCFrames(unittest.TestCase):
    def make_dut(self, cd_from="sys", cd_to="eth"):
        return CDCDUT(cd_from=cd_from, cd_to=cd_to)

    @staticmethod
    def wait(cycles):
        for _ in range(cycles):
            yield

    @staticmethod
    def send_frame(dut, words, first=True):
        for i, word in enumerate(words):
            yield dut.cdc.sink.valid.eq(1)
            yield dut.cdc.sink.data.eq(word)
            yield dut.cdc.sink.first.eq(int(first and i == 0))
            yield dut.cdc.sink.last.eq(int(i == len(words) - 1))
            yield
            while not (yield dut.cdc.sink.ready):
                yield
        yield dut.cdc.sink.valid.eq(0)
        yield dut.cdc.sink.first.eq(0)
        yield dut.cdc.sink.last.eq(0)

    @staticmethod
    def collect(dut, frames):
        yield "passive"
        yield dut.cdc.source.ready.eq(1)
        frame = []
        first = True
        while True:
            if (yield dut.cdc.source_frame_cancel):
                frame = []
                first = True
            if (yield dut.cdc.source.valid):
                if first:
                    assert (yield dut.cdc.source.first)
                frame.append((yield dut.cdc.source.data))
                if (yield dut.cdc.source.last):
                    frames.append(frame)
                    frame = []
                    first = True
                else:
                    first = False
            yield

    STATUS_NAMES = (
        "sink_frame_count", "sink_complete_count", "sink_cancel_count",
        "sink_cancelled_words", "sink_cancel_word_start", "sink_cancel_word_end",
        "sink_accepted_count", "sink_ended_count", "sink_cancelled_count", "sink_in_flight",
        "source_frame_count", "source_complete_count", "source_cancel_count",
        "source_accepted_count", "source_ended_count", "source_cancelled_count",
        "source_in_flight", "source_complete_word_start", "source_complete_word_end",
    )

    def record_status(self, dut, records):
        yield "passive"
        while True:
            snapshot = {}
            for name in self.STATUS_NAMES:
                snapshot[name] = (yield getattr(dut.cdc, name))
            records.append(snapshot)
            yield

    def test_frame_events_cross_both_clocks(self):
        dut    = self.make_dut()
        frames = []
        status = []

        def writer():
            yield from self.wait(8)
            yield from self.send_frame(dut, [0x10, 0x11, 0x12])
            yield from self.send_frame(dut, [0x20, 0x21])
            yield from self.wait(128)

        run_simulation(dut, {
            "sys": [writer(), self.record_status(dut, status)],
            "eth": [self.collect(dut, frames)],
        }, clocks={"sys": 10, "eth": 8})

        self.assertEqual(frames, [[0x10, 0x11, 0x12], [0x20, 0x21]])
        last = status[-1]
        self.assertEqual(last["sink_frame_count"], 2)
        self.assertEqual(last["sink_complete_count"], 2)
        self.assertEqual(last["source_frame_count"], 2)
        self.assertEqual(last["source_complete_count"], 2)
        self.assertEqual(last["source_accepted_count"], 2)
        self.assertEqual(last["sink_ended_count"], 2)
        self.assertEqual(last["sink_cancelled_count"], 0)
        self.assertEqual(last["source_cancelled_count"], 0)
        self.assertEqual(last["source_in_flight"], 0)
        self.assertEqual((last["source_complete_word_start"], last["source_complete_word_end"]),
                         (3, 5))

    def test_partial_frame_is_cancelled_not_completed(self):
        dut    = self.make_dut()
        frames = []
        status = []

        def writer():
            yield from self.wait(8)
            for word in [0xa0, 0xa1, 0xa2, 0xa3, 0xa4]:
                yield dut.cdc.sink.valid.eq(1)
                yield dut.cdc.sink.data.eq(word)
                yield dut.cdc.sink.first.eq(int(word == 0xa0))
                yield dut.cdc.sink.last.eq(0)
                yield
                while not (yield dut.cdc.sink.ready):
                    yield
            yield dut.cdc.sink.valid.eq(0)
            yield dut.cdc.sink.first.eq(0)
            yield from self.wait(64)
            yield dut.cd_sys.rst.eq(1)
            yield from self.wait(8)
            yield dut.cd_sys.rst.eq(0)
            yield from self.wait(64)
            yield from self.send_frame(dut, [0xb0, 0xb1, 0xb2, 0xb3])
            yield from self.wait(128)

        run_simulation(dut, {
            "sys": [writer(), self.record_status(dut, status)],
            "eth": [self.collect(dut, frames)],
        }, clocks={"sys": 10, "eth": 8})

        self.assertEqual(frames, [[0xb0, 0xb1, 0xb2, 0xb3]])
        last = status[-1]
        self.assertEqual(last["sink_cancel_count"], 1)
        self.assertEqual(last["source_cancel_count"], 1)
        self.assertEqual(last["sink_cancelled_words"], 5)
        self.assertEqual(last["sink_cancel_word_start"], 0)
        self.assertEqual(last["sink_cancel_word_end"], 5)
        self.assertEqual(last["sink_complete_count"], 1)
        self.assertEqual(last["source_complete_count"], 1)

    def test_completed_frame_result_survives_sink_reset(self):
        dut    = self.make_dut()
        frames = []
        status = []

        def writer():
            yield from self.wait(8)
            yield from self.send_frame(dut, [0x30, 0x31, 0x32])
            yield from self.wait(96)
            yield dut.cd_sys.rst.eq(1)
            yield from self.wait(8)
            yield dut.cd_sys.rst.eq(0)
            yield from self.wait(64)
            yield from self.send_frame(dut, [0x40, 0x41])
            yield from self.wait(128)

        run_simulation(dut, {
            "sys": [writer(), self.record_status(dut, status)],
            "eth": [self.collect(dut, frames)],
        }, clocks={"sys": 10, "eth": 8})

        self.assertEqual(frames, [[0x30, 0x31, 0x32], [0x40, 0x41]])
        last = status[-1]
        self.assertEqual(last["source_complete_count"], 2)
        self.assertEqual(last["source_cancel_count"], 0)
        self.assertEqual(last["sink_ended_count"], 2)
        self.assertEqual(last["sink_accepted_count"], 2)
        self.assertEqual(last["source_accepted_count"], 2)
        self.assertEqual(last["sink_in_flight"], 0)

    def test_identical_adjacent_frames_keep_distinct_boundaries(self):
        dut    = self.make_dut()
        frames = []
        status = []

        def writer():
            yield from self.wait(8)
            yield from self.send_frame(dut, [0xaa, 0xbb])
            yield from self.send_frame(dut, [0xaa, 0xbb])
            yield from self.wait(128)

        run_simulation(dut, {
            "sys": [writer(), self.record_status(dut, status)],
            "eth": [self.collect(dut, frames)],
        }, clocks={"sys": 10, "eth": 8})

        self.assertEqual(frames, [[0xaa, 0xbb], [0xaa, 0xbb]])
        last = status[-1]
        self.assertEqual(last["sink_frame_count"], 2)
        self.assertEqual(last["source_frame_count"], 2)
        self.assertEqual(last["source_complete_count"], 2)
        self.assertEqual(last["source_cancelled_count"], 0)

    def test_line_reset_during_end_wait_keeps_sink_completion(self):
        dut        = self.make_dut()
        frames     = []
        status     = []
        stalled    = dict(value=False)
        arm_stall  = dict(value=True)
        reset_done = dict(value=False)

        def writer():
            yield from self.wait(8)
            yield from self.send_frame(dut, [0x50, 0x51, 0x52, 0x53, 0x54])
            yield from self.wait(128)
            while not reset_done["value"]:
                yield
            yield from self.wait(64)
            yield from self.send_frame(dut, [0x60, 0x61])
            yield from self.wait(128)

        def reader():
            yield "passive"
            yield dut.cdc.source.ready.eq(1)
            frame = []
            consumed = 0
            while True:
                if (yield dut.cdc.source_frame_cancel):
                    frame = []
                if (yield dut.cdc.source.valid):
                    if (yield dut.cdc.source.ready):
                        if (yield dut.cdc.source.first):
                            frame = []
                        frame.append((yield dut.cdc.source.data))
                        consumed += 1
                        if (yield dut.cdc.source.last):
                            frames.append(frame)
                            frame = []
                        elif arm_stall["value"] and (consumed == 4):
                            yield dut.cdc.source.ready.eq(0)
                            stalled["value"] = True
                if stalled["value"]:
                    yield dut.cd_eth.rst.eq(1)
                    yield from self.wait(8)
                    yield dut.cd_eth.rst.eq(0)
                    stalled["value"] = False
                    arm_stall["value"] = False
                    while (yield dut.cdc.source.valid):
                        yield
                    yield dut.cdc.source.ready.eq(1)
                    reset_done["value"] = True
                yield

        run_simulation(dut, {
            "sys": [writer(), self.record_status(dut, status)],
            "eth": [reader()],
        }, clocks={"sys": 10, "eth": 8})

        self.assertIn([0x60, 0x61], frames)
        self.assertNotIn([0x50, 0x51, 0x52, 0x53, 0x54], frames)
        last = status[-1]
        self.assertEqual(last["sink_complete_count"], 2)
        self.assertEqual(last["sink_cancel_count"], 0)
        self.assertEqual(last["source_complete_count"], 1)
        self.assertEqual(last["source_cancel_count"], 1)


class StreamPHY(LiteXModule):
    dw                      = 8
    integrated_ifg_inserter = True
    def __init__(self):
        self.sink   = stream.Endpoint(eth_phy_description(8))
        self.source = stream.Endpoint(eth_phy_description(8))


class MACCoreDUT(LiteXModule):
    def __init__(self):
        self.cd_sys    = ClockDomain("sys")
        self.cd_eth_tx = ClockDomain("eth_tx")
        self.cd_eth_rx = ClockDomain("eth_rx")
        self.phy       = StreamPHY()
        self.core      = LiteEthMACCore(self.phy, dw=8,
            with_preamble_crc      = False,
            with_padding           = False,
            with_store_and_forward = True,
        )


class TestMACCoreReset(unittest.TestCase):
    def test_tx_sys_reset_mid_frame(self):
        # A frame interrupted by a SoC reset must not be left in the eth_tx packet FIFO, where it
        # would be merged with the next frame.
        dut    = MACCoreDUT()
        frames = []
        state  = dict(done=False)

        def write(datas, last=True):
            for i, data in enumerate(datas):
                yield dut.core.sink.valid.eq(1)
                yield dut.core.sink.data.eq(data)
                yield dut.core.sink.last.eq(int(last and (i == len(datas) - 1)))
                yield
                while not (yield dut.core.sink.ready):
                    yield
            yield dut.core.sink.valid.eq(0)

        def sys_generator():
            for _ in range(16):
                yield
            yield from write([0xa0, 0xa1, 0xa2, 0xa3, 0xa4], last=False)
            for _ in range(64):
                yield
            yield dut.cd_sys.rst.eq(1)
            for _ in range(8):
                yield
            yield dut.cd_sys.rst.eq(0)
            for _ in range(64):
                yield
            yield from write([0xb0, 0xb1, 0xb2, 0xb3])
            for _ in range(256):
                yield

        def phy_generator():
            yield "passive"
            yield dut.phy.sink.ready.eq(1)
            frame = []
            while True:
                if (yield dut.phy.sink.valid):
                    frame.append((yield dut.phy.sink.data))
                    if (yield dut.phy.sink.last):
                        frames.append(frame)
                        frame = []
                yield

        run_simulation(dut, {"sys": [sys_generator()], "eth_tx": [phy_generator()]},
            clocks={"sys": 10, "eth_tx": 8, "eth_rx": 8})

        self.assertEqual(frames, [[0xb0, 0xb1, 0xb2, 0xb3]])


if __name__ == "__main__":
    unittest.main()
