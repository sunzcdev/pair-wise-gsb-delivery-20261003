#
# This file is part of LitePCIe.
#
# Copyright (c) 2026 Enjoy-Digital <enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

import unittest

from litex.gen import *

from litepcie.phy.axis_adapters import MAxisRCAdapter


def _field(value, msb, lsb):
    return (value >> lsb) & ((1 << (msb - lsb + 1)) - 1)


def _rc_headers(data):
    dwlen       = _field(data, 41, 32)
    attr        = _field(data, 93, 92)
    tc          = _field(data, 91, 89)
    bytecnt     = _field(data, 27, 16)
    cmpstatus   = _field(data, 45, 43)
    completerid = _field(data, 87, 72)
    lowaddr     = _field(data, 6, 0)
    tag         = _field(data, 71, 64)
    requesterid = _field(data, 63, 48)

    if _field(data, 29, 29):
        fmt = 0b000 if bytecnt == 0 else 0b010
        typ = 0b01011
    else:
        fmt = 0b000 if bytecnt == 0 else 0b010
        typ = 0b01010

    header0 = 0
    header0 |= dwlen
    header0 |= attr << 12
    header0 |= tc << 20
    header0 |= typ << 24
    header0 |= fmt << 29
    header0 |= bytecnt << 32
    header0 |= cmpstatus << 45
    header0 |= completerid << 48

    header1 = 0
    header1 |= lowaddr
    header1 |= tag << 8
    header1 |= requesterid << 16
    header1 |= _field(data, 127, 96) << 32
    return header0, header1


def _rc_raw_header(*, bytecnt, cmpstatus, tag, dwlen=None, requesterid=0xCDEF,
                   completerid=0x4567, lowaddr=0x35, bcm=0, poison=0, attr=0, tc=0):
    # Build a Completion descriptor as presented by the Xilinx hard IP on the raw RC stream
    # (bit positions match the fields decoded by MAxisRCAdapter).
    if dwlen is None:
        dwlen = bytecnt // 4
    data = 0
    data |= (dwlen & 0x3FF) << 32
    data |= (attr & 0x3) << 92
    data |= (tc & 0x7) << 89
    data |= (bytecnt & 0xFFF) << 16
    data |= (cmpstatus & 0x7) << 43
    data |= (poison & 0x1) << 46
    data |= (bcm & 0x1) << 29
    data |= (completerid & 0xFFFF) << 72
    data |= (lowaddr & 0x7F) << 0
    data |= (tag & 0xFF) << 64
    data |= (requesterid & 0xFFFF) << 48
    return data


def _out_cmpstatus(data):
    # cmpstatus of the LitePCIe-formatted output header (header0, low 64 bits), bits 45:43.
    return (data >> 45) & 0x7


def _out_tag(data):
    # Tag of the LitePCIe-formatted output header (header1, bits 64..127), bits 72:65.
    return (data >> (64 + 8)) & 0xFF


class TestMAxisRCAdapter(unittest.TestCase):
    def _run_case(self, data_width):
        keep_width = data_width // 8
        dut = MAxisRCAdapter(data_width)

        data0 = int("123456789abcdef0fedcba9876543210" * (data_width // 128), 16)
        data1 = int("0f1e2d3c4b5a69788796a5b4c3d2e1f0" * (data_width // 128), 16)
        user0 = (1 << 42) | 0x1555_aa55_1234
        user1 = 0x0f0f_aaaa_55aa
        user0 &= (1 << 85) - 1
        user1 &= (1 << 85) - 1

        beats = []

        @passive
        def monitor():
            while len(beats) < 2:
                if (yield dut.m_axis_tvalid):
                    beats.append({
                        "data":  (yield dut.m_axis_tdata),
                        "keep":  (yield dut.m_axis_tkeep),
                        "last":  (yield dut.m_axis_tlast),
                        "user":  (yield dut.m_axis_tuser),
                        "sop":   (yield dut.m_axis_sop),
                        "ready": (yield dut.s_axis_tready),
                    })
                yield

        def stim():
            yield dut.m_axis_tready.eq(1)
            yield

            yield dut.s_axis_tvalid.eq(1)
            yield dut.s_axis_tlast.eq(0)
            yield dut.s_axis_tdata.eq(data0)
            yield dut.s_axis_tuser.eq(user0)
            yield dut.s_axis_tkeep.eq(0)
            yield

            yield dut.s_axis_tlast.eq(1)
            yield dut.s_axis_tdata.eq(data1)
            yield dut.s_axis_tuser.eq(user1)
            yield

            yield dut.s_axis_tvalid.eq(0)
            yield dut.s_axis_tlast.eq(0)
            yield

        run_simulation(dut, [stim(), monitor()], vcd_name=None)

        self.assertEqual(len(beats), 2)
        self.assertEqual(beats[0]["ready"], 0b1111)
        self.assertEqual(beats[1]["ready"], 0b1111)

        header0, header1 = _rc_headers(data0)
        if data_width == 128:
            exp_data0 = (header1 << 64) | header0
            exp_keep0 = (1 << keep_width) - 1
            exp_user0 = ((user0 >> 42) & 0x1) | (((data0 >> 46) & 0x1) << 1) | (1 << 14)
        else:
            exp_data0 = ((data0 >> 128) << 128) | (header1 << 64) | header0
            exp_keep0 = ((((user0 >> 12) << 12) | 0xFFF) & ((1 << keep_width) - 1))
            exp_user0 = ((user0 >> 42) & 0x1) | (((data0 >> 46) & 0x1) << 1)

        exp_data1 = data1
        exp_keep1 = user1 & ((1 << keep_width) - 1)
        exp_user1 = ((user1 >> 42) & 0x1) | (((data0 >> 46) & 0x1) << 1)

        self.assertEqual(beats[0]["sop"], 1)
        self.assertEqual(beats[1]["sop"], 0)
        self.assertEqual(beats[0]["data"], exp_data0)
        self.assertEqual(beats[0]["keep"], exp_keep0)
        self.assertEqual(beats[0]["last"], 0)
        self.assertEqual(beats[0]["user"] & ((1 << 22) - 1), exp_user0)
        self.assertEqual(beats[1]["data"], exp_data1)
        self.assertEqual(beats[1]["keep"], exp_keep1)
        self.assertEqual(beats[1]["last"], 1)
        self.assertEqual(beats[1]["user"] & ((1 << 22) - 1), exp_user1)

    def test_m_axis_rc_adapter_128(self):
        self._run_case(data_width=128)

    def test_m_axis_rc_adapter_256(self):
        self._run_case(data_width=256)

    def test_m_axis_rc_adapter_512(self):
        self._run_case(data_width=512)

    def test_m_axis_rc_adapter_256_backpressure(self):
        in_beats = [
            dict(
                data=int("123456789abcdef0fedcba9876543210" * 2, 16),
                user=((1 << 42) | 0x1234_5678_9abc) & ((1 << 85) - 1),
                last=0,
            ),
            dict(
                data=int("0f1e2d3c4b5a69788796a5b4c3d2e1f0" * 2, 16),
                user=(0x0f0f_aaaa_55aa) & ((1 << 85) - 1),
                last=1,
            ),
        ]

        def run(ready_pattern):
            dut = MAxisRCAdapter(256)
            out_beats = []

            @passive
            def monitor():
                while len(out_beats) < 2:
                    if (yield dut.m_axis_tvalid) and (yield dut.m_axis_tready):
                        out_beats.append((
                            (yield dut.m_axis_tdata),
                            (yield dut.m_axis_tkeep),
                            (yield dut.m_axis_tlast),
                            (yield dut.m_axis_tuser),
                            (yield dut.m_axis_sop),
                        ))
                    yield

            def stim():
                yield dut.s_axis_tvalid.eq(0)
                yield dut.s_axis_tlast.eq(0)
                yield
                cyc = 0
                i = 0
                while i < len(in_beats):
                    yield dut.m_axis_tready.eq(1 if ready_pattern[cyc % len(ready_pattern)] else 0)
                    beat = in_beats[i]
                    yield dut.s_axis_tvalid.eq(1)
                    yield dut.s_axis_tdata.eq(beat["data"])
                    yield dut.s_axis_tuser.eq(beat["user"])
                    yield dut.s_axis_tlast.eq(beat["last"])
                    if (yield dut.s_axis_tready[0]):
                        i += 1
                    cyc += 1
                    yield
                yield dut.s_axis_tvalid.eq(0)
                for _ in range(32):
                    yield dut.m_axis_tready.eq(1 if ready_pattern[cyc % len(ready_pattern)] else 0)
                    cyc += 1
                    yield

            run_simulation(dut, [stim(), monitor()], vcd_name=None)
            return out_beats

        ready_all_ones = [1] * 128
        ready_bursty = [1 if ((i * 17 + 3) % 7) not in [0, 1] else 0 for i in range(128)]
        ref = run(ready_all_ones)
        got = run(ready_bursty)
        self.assertEqual(got, ref)

    def _run_poison_ecrc_matrix_case(self, data_width, poison_data, ecrc_user):
        dut = MAxisRCAdapter(data_width)
        beats = []

        data = int("123456789abcdef0fedcba9876543210" * (data_width // 128), 16)
        data &= ~(1 << 46)
        data |= (poison_data & 0x1) << 46
        user = (ecrc_user & 0x1) << 42

        @passive
        def monitor():
            for _ in range(8):
                if (yield dut.m_axis_tvalid):
                    beats.append((yield dut.m_axis_tuser))
                yield

        def stim():
            yield dut.m_axis_tready.eq(1)
            yield
            yield dut.s_axis_tvalid.eq(1)
            yield dut.s_axis_tlast.eq(1)
            yield dut.s_axis_tdata.eq(data)
            yield dut.s_axis_tuser.eq(user)
            yield dut.s_axis_tkeep.eq(0)
            yield
            yield dut.s_axis_tvalid.eq(0)
            yield

        run_simulation(dut, [stim(), monitor()], vcd_name=None)
        self.assertGreaterEqual(len(beats), 1)
        return beats[0]

    def test_poison_ecrc_matrix_all_widths(self):
        for data_width in [128, 256, 512]:
            for poison_data in [0, 1]:
                for ecrc_user in [0, 1]:
                    out_user = self._run_poison_ecrc_matrix_case(
                        data_width=data_width,
                        poison_data=poison_data,
                        ecrc_user=ecrc_user,
                    )
                    self.assertEqual(out_user & 0x1, ecrc_user)
                    self.assertEqual((out_user >> 1) & 0x1, poison_data)


class TestMAxisRCAdapterHeaderOnlyCompletion(unittest.TestCase):
    """Header-only (no-payload) error Completions keep only the 4-DWord header valid."""

    HEADER_KEEP = 0xFFF  # 12 valid header bytes, payload lanes deasserted.

    def _run(self, data_width, in_packets, ready_pattern=None):
        dut = MAxisRCAdapter(data_width)
        keep_width = data_width // 8
        beats = []
        flat_beats = [beat for packet in in_packets for beat in packet]

        @passive
        def monitor():
            for _ in range(256):
                if (yield dut.m_axis_tvalid) and (yield dut.m_axis_tready):
                    beats.append({
                        "data":  (yield dut.m_axis_tdata),
                        "keep":  (yield dut.m_axis_tkeep),
                        "last":  (yield dut.m_axis_tlast),
                        "sop":   (yield dut.m_axis_sop),
                    })
                yield

        def stim():
            yield dut.m_axis_tready.eq(1 if ready_pattern is None else ready_pattern[0])
            yield
            cyc = 0
            for beat in flat_beats:
                accepted = False
                while not accepted:
                    if ready_pattern is not None:
                        yield dut.m_axis_tready.eq(ready_pattern[cyc % len(ready_pattern)])
                    yield dut.s_axis_tvalid.eq(1)
                    yield dut.s_axis_tdata.eq(beat["data"])
                    yield dut.s_axis_tuser.eq(beat["user"])
                    yield dut.s_axis_tlast.eq(beat["last"])
                    yield
                    accepted = bool((yield dut.s_axis_tready[0]))
                    cyc += 1
            yield dut.s_axis_tvalid.eq(0)
            yield dut.s_axis_tlast.eq(0)

        run_simulation(dut, [stim(), monitor()], vcd_name=None)
        return beats, keep_width

    def _error_packet(self, tag, status):
        return [{
            "data": _rc_raw_header(bytecnt=0, cmpstatus=status, tag=tag),
            "user": 0,
            "last": 1,
        }]

    def _short_success_packet(self, data_width, tag, payload_dword=0xDEADBEEF):
        keep_width = data_width // 8
        payload = payload_dword
        return [
            {"data": _rc_raw_header(bytecnt=4, cmpstatus=0, tag=tag), "user": 0, "last": 0},
            {"data": payload, "user": (1 << keep_width) - 1, "last": 1},
        ]

    def test_header_only_error_keeps_header_bytes_only_all_widths(self):
        for width in (128, 256, 512):
            beats, keep_width = self._run(width, [self._error_packet(tag=0x11, status=0b001)])
            self.assertEqual(len(beats), 1)
            beat = beats[0]
            self.assertEqual(beat["sop"], 1)
            self.assertEqual(beat["last"], 1)
            self.assertEqual(beat["keep"], self.HEADER_KEEP)
            self.assertEqual(_out_cmpstatus(beat["data"]), 0b001)
            self.assertEqual(_out_tag(beat["data"]), 0x11)

    def test_two_consecutive_errors_each_terminate_all_widths(self):
        for width in (128, 256, 512):
            packets = (
                [self._error_packet(tag=0x11, status=0b001)] +
                [self._error_packet(tag=0x33, status=0b100)]
            )
            beats, _ = self._run(width, packets)
            self.assertEqual(len(beats), 2)
            for beat in beats:
                self.assertEqual(beat["sop"], 1)
                self.assertEqual(beat["last"], 1)
                self.assertEqual(beat["keep"], self.HEADER_KEEP)
            self.assertEqual(_out_tag(beats[0]["data"]), 0x11)
            self.assertEqual(_out_cmpstatus(beats[0]["data"]), 0b001)
            self.assertEqual(_out_tag(beats[1]["data"]), 0x33)
            self.assertEqual(_out_cmpstatus(beats[1]["data"]), 0b100)

    def test_error_then_short_success_does_not_share_data_all_widths(self):
        for width in (128, 256, 512):
            packets = (
                [self._error_packet(tag=0x11, status=0b001)] +
                [self._short_success_packet(width, tag=0x22)]
            )
            beats, keep_width = self._run(width, packets)
            self.assertEqual(len(beats), 3)
            # Error completion: header only, classified as error, its own tag.
            self.assertEqual(beats[0]["sop"], 1)
            self.assertEqual(beats[0]["last"], 1)
            self.assertEqual(beats[0]["keep"], self.HEADER_KEEP)
            self.assertEqual(_out_cmpstatus(beats[0]["data"]), 0b001)
            self.assertEqual(_out_tag(beats[0]["data"]), 0x11)
            # Short success: header beat then a payload beat, both carrying the success tag.
            self.assertEqual(beats[1]["sop"], 1)
            self.assertEqual(beats[1]["last"], 0)
            self.assertEqual(_out_cmpstatus(beats[1]["data"]), 0)
            self.assertEqual(_out_tag(beats[1]["data"]), 0x22)
            self.assertEqual(beats[2]["sop"], 0)
            self.assertEqual(beats[2]["last"], 1)
            self.assertEqual(beats[2]["data"] & 0xFFFFFFFF, 0xDEADBEEF)
            self.assertEqual(beats[2]["keep"] & 0xF, 0xF)

    def test_header_only_error_survives_backpressure_all_widths(self):
        ready_bursty = [1 if (i % 3) else 0 for i in range(64)]
        for width in (128, 256, 512):
            packets = (
                [self._error_packet(tag=0x11, status=0b001)] +
                [self._error_packet(tag=0x33, status=0b100)] +
                [self._short_success_packet(width, tag=0x22)]
            )
            ref_beats, _ = self._run(width, packets)
            got_beats, _ = self._run(width, packets, ready_pattern=ready_bursty)
            self.assertEqual(got_beats, ref_beats)
            self.assertEqual([b["keep"] for b in got_beats[:2]],
                             [self.HEADER_KEEP, self.HEADER_KEEP])

    def test_cross_beat_payload_keeps_header_and_tail_all_widths(self):
        for width in (128, 256, 512):
            keep_width = width // 8
            lanes = width // 32
            # Payload fills the SOP beat remainder, a whole beat, and leaves a 3-DWord tail.
            payload_dws = (lanes - 4) + lanes + 3
            hdr = _rc_raw_header(bytecnt=4 * payload_dws, cmpstatus=0, tag=0x44,
                                  dwlen=payload_dws)
            all_keep = (1 << keep_width) - 1
            packet = [[
                {"data": hdr,        "user": 0,         "last": 0},
                {"data": all_keep,   "user": all_keep,  "last": 0},
                {"data": all_keep,   "user": 0xFFF,     "last": 1},
            ]]
            beats, _ = self._run(width, packet)
            self.assertEqual(len(beats), 3)
            # SOP beat: header plus the first payload DWords, not treated as header-only.
            # 128-bit presents the header DWords and the first payload DWords of the beat; the wide
            # interfaces assert only the 12 header bytes on SOP (embedded payload is shifted out by
            # the header extracter from the following beats).
            sop_keep = all_keep if width == 128 else self.HEADER_KEEP
            self.assertEqual(beats[0]["sop"], 1)
            self.assertEqual(beats[0]["last"], 0)
            self.assertEqual(beats[0]["keep"], sop_keep)
            # Middle beat fully valid.
            self.assertEqual(beats[1]["sop"], 0)
            self.assertEqual(beats[1]["last"], 0)
            self.assertEqual(beats[1]["keep"], all_keep)
            # Tail beat: only the 3 final DWords valid, carries the end of the Completion.
            self.assertEqual(beats[2]["sop"], 0)
            self.assertEqual(beats[2]["last"], 1)
            self.assertEqual(beats[2]["keep"], 0xFFF)
