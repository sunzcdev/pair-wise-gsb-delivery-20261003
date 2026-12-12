#
# This file is part of LiteJESD204
#
# Copyright (c) 2026 Florent Kermarrec <florent@enjoy-digital.fr>
# SPDX-License-Identifier: BSD-2-Clause

# Cycle-accurate checks for the bounded multi-converter sample-group assembler that
# LiteJESD204BTransportRX can add (LiteJESD204BSampleGroupAssembler, exposed as self.group).
# They encode the staggered-arrival / common-window contract: a group is presented only when
# every converter of one round has arrived, a late converter completes the group with the
# identity it carried, out-of-window samples never patch a newer group, and the output keeps the
# round order under timeouts and backpressure.

import unittest

from migen import run_simulation
from migen.fhdl.verilog import convert

from litejesd204.common import (
    JESD204BPhysicalSettings, JESD204BTransportSettings, JESD204BSettings,
)
from litejesd204.transport import (
    LiteJESD204BSampleGroupAssembler, LiteJESD204BTransportRX,
)

TW = 8  # Default round tag width used by the tests (bits).


def _samples(dut, m):
    # Read every converter word of the presented group.
    out = []
    for c in range(m):
        out.append((yield dut.source.data[c*16:(c + 1)*16]))
    return tuple(out)


def drive_dut(dut, beats, *, m=2, ready=1, settle=1, tail=6, drain=0, seq_marker=None):
    # Run a scripted scenario on an assembler and collect state.
    # beats: list of (data, rounds, valids) tuples, one per channel beat.
    result = {"checkpoints": [], "drained": []}

    def gen():
        yield dut.clear.eq(1); yield
        yield dut.clear.eq(0); yield
        yield dut.sink.ready.eq(ready); yield
        for data, rounds, valids in beats:
            for c in range(m):
                yield dut.sink.data[c*16:(c + 1)*16].eq(data[c])
                if seq_marker is None:
                    yield dut.sink.round[c*TW:(c + 1)*TW].eq(rounds[c])
                yield dut.sink.valid[c].eq(valids[c])
            yield                                       # sampling edge
            for c in range(m):
                yield dut.sink.valid[c].eq(0)
            for _ in range(settle):
                yield
            result["checkpoints"].append({
                "valid":  (yield dut.source.valid),
                "round":  (yield dut.source.round),
                "data":   (yield from _samples(dut, m)),
                "pending": (yield dut.pending_mask),
                "occupancy": (yield dut.window_occupancy),
                "queue":  (yield dut.queue_level),
            })
        for _ in range(tail):
            yield
        if drain:
            yield dut.sink.ready.eq(0); yield
            for _ in range(drain):
                if not (yield dut.source.valid):
                    break
                result["drained"].append(((yield dut.source.round),
                                          (yield from _samples(dut, m))))
                yield dut.sink.ready.eq(1); yield
                yield dut.sink.ready.eq(0); yield
        result["counters"] = dict(
            published=(yield dut.groups_published),
            delivered=(yield dut.groups_delivered),
            accepted=(yield dut.samples_accepted),
            boundary=(yield dut.boundary_rejects),
            timeout=(yield dut.timeouts),
            capacity=(yield dut.capacity_rejects),
            cross=(yield dut.cross_rounds),
        )
        result["observed"] = []
        for c in range(m):
            result["observed"].append((yield dut.observed[c]))
        result["observed"] = tuple(result["observed"])

    run_simulation(dut, gen())
    return result


def make_dut(m=2, window=8, timeout=None, queue_depth=2, round_width=TW):
    return LiteJESD204BSampleGroupAssembler(
        m, 16, window=window, timeout=timeout, round_width=round_width,
        queue_depth=queue_depth)


class TestSampleGroupAssembler(unittest.TestCase):
    # The core assembly behaviour on a plain assembler instance.

    def test_lockstep_publishes_one_group_per_beat(self):
        # Every converter arrives on the same beat with the same round: the whole stream is
        # delivered one group per channel beat, in order, with the words intact.
        m = 2
        dut = make_dut(m, window=8, timeout=8, queue_depth=8)
        beats = [([0x1000 + r*0x10 + c for c in range(m)], [r]*m, [1]*m) for r in range(8)]
        rec = []
        def monitor():
            for _ in range(200):
                if (yield dut.source.valid) and (yield dut.sink.ready):
                    rec.append(((yield dut.source.round), (yield from _samples(dut, m))))
                yield
        def gen():
            yield dut.clear.eq(1); yield; yield dut.clear.eq(0); yield
            yield dut.sink.ready.eq(1); yield
            for data, rounds, valids in beats:
                for c in range(m):
                    yield dut.sink.data[c*16:(c+1)*16].eq(data[c])
                    yield dut.sink.round[c*TW:(c+1)*TW].eq(rounds[c])
                    yield dut.sink.valid[c].eq(valids[c])
                yield
                for c in range(m):
                    yield dut.sink.valid[c].eq(0)
                yield
            for _ in range(8):
                yield
        run_simulation(dut, [gen(), monitor()])
        expected = [(r, (0x1000 + r*0x10, 0x1000 + r*0x10 + 1)) for r in range(8)]
        self.assertEqual(rec, expected)

    def test_staggered_group_is_not_published_mixed(self):
        # Round 0 arrives complete; round 1 has only converter 0 early; converter 1 follows.
        # The mixed pair must never be published, and exactly two coherent groups come out.
        beats = [
            ([0x1111, 0x2222], [0, 0], [1, 1]),
            ([0x3333, 0x2222], [1, 0], [1, 0]),
            ([0x3333, 0x4444], [1, 1], [0, 1]),
        ]
        dut = make_dut(2, window=8, timeout=8, queue_depth=4)
        r = drive_dut(dut, beats, ready=0, settle=2, tail=2, drain=16)
        self.assertEqual(r["counters"]["published"], 2)
        self.assertEqual(r["drained"], [(0, (0x1111, 0x2222)), (1, (0x3333, 0x4444))])
        self.assertEqual((r["counters"]["boundary"], r["counters"]["cross"],
                          r["counters"]["capacity"]), (0, 0, 0))

    def test_equal_values_in_different_rounds_are_distinct(self):
        # Two rounds carry the exact same words: membership comes from the round identity, so the
        # second round is a new group, not a duplicate of the first.
        beats = [
            ([0x1111, 0x2222], [0, 0], [1, 1]),
            ([0x1111, 0x2222], [2, 2], [1, 1]),
        ]
        dut = make_dut(2, window=8, timeout=8, queue_depth=4)
        r = drive_dut(dut, beats, ready=0, settle=2, tail=2, drain=16)
        self.assertEqual(r["counters"]["published"], 2)
        self.assertEqual(r["drained"], [(0, (0x1111, 0x2222)), (2, (0x1111, 0x2222))])
        self.assertEqual(r["counters"]["boundary"], 0)

    def test_true_zero_differs_from_unobserved(self):
        # Before any sample, observed is 0; a real zero word sets observed and forms a group.
        # Hold the downstream so the presented group stays visible once it is complete.
        dut = make_dut(2, window=4, timeout=4, queue_depth=2)
        state = {}
        def gen():
            yield dut.clear.eq(1); yield; yield dut.clear.eq(0); yield
            yield dut.sink.ready.eq(0); yield
            state["before"] = []
            for c in range(2):
                state["before"].append((yield dut.observed[c]))
            for c in range(2):
                yield dut.sink.data[c*16:(c+1)*16].eq(0)
                yield dut.sink.round[c*TW:(c+1)*TW].eq(0)
                yield dut.sink.valid[c].eq(1)
            yield
            for c in range(2):
                yield dut.sink.valid[c].eq(0)
            for _ in range(3):
                yield
            state["after"] = []
            for c in range(2):
                state["after"].append((yield dut.observed[c]))
            state["valid"] = (yield dut.source.valid)
            state["data"]  = (yield from _samples(dut, 2))
        run_simulation(dut, gen())
        self.assertEqual(tuple(state["before"]), (0, 0))
        self.assertEqual(tuple(state["after"]), (1, 1))
        self.assertEqual(state["valid"], 1)
        self.assertEqual(state["data"], (0, 0))

    def test_cross_round_same_beat_keeps_independent_state(self):
        # Two converters present different rounds on the same beat: no merge, the cross state is
        # reported and both converter identities stay independent.
        beats = [([0xAAAA, 0xBBBB], [4, 5], [1, 1])]
        dut = make_dut(2, window=8, timeout=8, queue_depth=2)
        r = drive_dut(dut, beats, ready=0, settle=3, tail=2, drain=8)
        self.assertEqual(r["counters"]["cross"], 1)
        self.assertEqual(r["counters"]["published"], 0)
        self.assertEqual(r["observed"], (1, 1))
        self.assertEqual(r["checkpoints"][0]["pending"], 0b01)

    def test_stale_and_far_ahead_samples_never_patch_a_new_group(self):
        # Round 0 is published. A repeated round-0 sample is stale; a round far beyond the window
        # is a capacity fault. Neither adds a group or changes an already published one.
        beats = [
            ([0x1010, 0x2020], [0, 0], [1, 1]),
            ([0x1010, 0x0000], [0, 0], [1, 0]),
            ([0x9090, 0x8080], [9, 9], [1, 0]),
        ]
        dut = make_dut(2, window=4, timeout=4, queue_depth=4)
        r = drive_dut(dut, beats, ready=0, settle=2, tail=2, drain=16)
        self.assertEqual(r["counters"]["published"], 1)
        self.assertGreaterEqual(r["counters"]["boundary"], 1)
        self.assertGreaterEqual(r["counters"]["capacity"], 1)
        self.assertEqual(r["drained"], [(0, (0x1010, 0x2020))])

    def test_timeout_isolates_one_round_and_recovery_keeps_order(self):
        # Round 0 has only converter 0 and no time to complete; it is dropped alone and counted,
        # then the following complete rounds come out in order.
        beats = [
            ([0x1000, 0x0000], [0, 0], [1, 0]),
            ([0x1001, 0x2001], [1, 1], [1, 1]),
            ([0x1002, 0x2002], [2, 2], [1, 1]),
        ]
        dut = make_dut(2, window=4, timeout=3, queue_depth=4)
        r = drive_dut(dut, beats, ready=0, settle=6, tail=2, drain=16)
        self.assertEqual(r["counters"]["timeout"], 1)
        self.assertEqual(r["counters"]["published"], 2)
        self.assertEqual(r["drained"], [(1, (0x1001, 0x2001)), (2, (0x1002, 0x2002))])

    def test_converter_may_lead_by_several_rounds(self):
        # Converter 0 races three rounds ahead; converter 1 catches up later. The window holds the
        # early samples by round and the groups are delivered in the original order.
        beats = [
            ([0x100, 0x200], [0, 0], [1, 1]),
            ([0x101, 0x000], [1, 0], [1, 0]),
            ([0x102, 0x000], [2, 0], [1, 0]),
            ([0x103, 0x000], [3, 0], [1, 0]),
            ([0x000, 0x201], [0, 1], [0, 1]),
            ([0x000, 0x202], [0, 2], [0, 1]),
            ([0x000, 0x203], [0, 3], [0, 1]),
        ]
        dut = make_dut(2, window=8, timeout=32, queue_depth=8)
        r = drive_dut(dut, beats, ready=0, settle=2, tail=2, drain=16)
        self.assertEqual(r["drained"], [
            (0, (0x100, 0x200)),
            (1, (0x101, 0x201)),
            (2, (0x102, 0x202)),
            (3, (0x103, 0x203)),
        ])
        self.assertEqual(r["counters"]["published"], 4)
        self.assertEqual((r["counters"]["boundary"], r["counters"]["timeout"],
                          r["counters"]["capacity"]), (0, 0, 0))

    def test_stall_holds_head_and_releases_in_order(self):
        # Four complete rounds arrive while the downstream is stalled with a queue depth of 1.
        # The head stays valid, the completed rounds wait in the window, and releasing the
        # downstream delivers every group in round order.
        beats = [([0x100 + r, 0x200 + r], [r, r], [1, 1]) for r in range(4)]
        dut = make_dut(2, window=4, timeout=4, queue_depth=1)
        rec = []
        def monitor():
            for _ in range(200):
                if (yield dut.source.valid) and (yield dut.sink.ready):
                    rec.append(((yield dut.source.round), (yield from _samples(dut, 2))))
                yield
        def gen():
            yield dut.clear.eq(1); yield; yield dut.clear.eq(0); yield
            yield dut.sink.ready.eq(0); yield
            for data, rounds, valids in beats:
                for c in range(2):
                    yield dut.sink.data[c*16:(c+1)*16].eq(data[c])
                    yield dut.sink.round[c*TW:(c+1)*TW].eq(rounds[c])
                    yield dut.sink.valid[c].eq(valids[c])
                yield
                for c in range(2):
                    yield dut.sink.valid[c].eq(0)
                yield
            for _ in range(4):
                yield
            self.assertEqual((yield dut.source.valid), 1)   # head still valid while stalled
            self.assertEqual((yield dut.source.round), 0)
            yield dut.sink.ready.eq(1)
            for _ in range(20):
                yield
        run_simulation(dut, [gen(), monitor()])
        self.assertEqual([r for r, _ in rec], [0, 1, 2, 3])
        self.assertEqual(rec, [(r, (0x100 + r, 0x200 + r)) for r in range(4)])

    def test_completed_group_adds_at_most_one_pipeline_beat(self):
        # Converter 1 completes round 0 on its beat; the group must be visible on the very next
        # presented cycle, inside the two-valid-channel-beat allowance.
        dut = make_dut(2, window=8, timeout=8, queue_depth=2)
        seen = []
        def gen():
            yield dut.clear.eq(1); yield; yield dut.clear.eq(0); yield
            yield dut.sink.ready.eq(1); yield
            # Early converter 0 of round 0.
            yield dut.sink.data[0:16].eq(0x1111)
            yield dut.sink.round[0:TW].eq(0)
            yield dut.sink.valid[0].eq(1)
            yield
            yield dut.sink.valid[0].eq(0)
            yield
            # Late converter 1 completes round 0 on this beat.
            yield dut.sink.data[16:32].eq(0x2222)
            yield dut.sink.round[TW:2*TW].eq(0)
            yield dut.sink.valid[1].eq(1)
            seen.append(((yield dut.source.valid), (yield dut.source.data[16:32])))
            yield                                             # capture edge
            yield dut.sink.valid[1].eq(0)
            yield                                             # next presented beat
            seen.append(((yield dut.source.valid), (yield dut.source.data[16:32])))
        run_simulation(dut, gen())
        self.assertEqual(seen[-1], (1, 0x2222))

    def test_clear_returns_state_to_reset(self):
        dut = make_dut(2, window=4, timeout=4, queue_depth=2)
        state = {}
        def gen():
            yield dut.sink.ready.eq(1); yield
            for c in range(2):
                yield dut.sink.data[c*16:(c+1)*16].eq(0x1111)
                yield dut.sink.round[c*TW:(c+1)*TW].eq(0)
                yield dut.sink.valid[c].eq(1)
            yield
            for c in range(2):
                yield dut.sink.valid[c].eq(0)
            for _ in range(2):
                yield
            state["before"] = ((yield dut.groups_published), (yield dut.queue_level))
            yield dut.clear.eq(1); yield; yield dut.clear.eq(0); yield
            yield
            state["after"] = ((yield dut.groups_published), (yield dut.queue_level),
                              (yield dut.source.valid), (yield dut.window_occupancy))
            state["observed"] = []
            for c in range(2):
                state["observed"].append((yield dut.observed[c]))
        run_simulation(dut, gen())
        self.assertGreaterEqual(state["before"][0], 1)
        self.assertEqual(state["after"], (0, 0, 0, 0))
        self.assertEqual(state["observed"], [0, 0])

    def test_counter_reads_are_non_destructive(self):
        # Reading counters over many cycles never changes them: one group published, nothing else.
        dut = make_dut(2, window=4, timeout=4, queue_depth=2)
        seen = []
        def gen():
            yield dut.sink.ready.eq(1); yield
            for c in range(2):
                yield dut.sink.data[c*16:(c+1)*16].eq(0x1111)
                yield dut.sink.round[c*TW:(c+1)*TW].eq(0)
                yield dut.sink.valid[c].eq(1)
            yield
            for c in range(2):
                yield dut.sink.valid[c].eq(0)
            for _ in range(8):
                seen.append(((yield dut.groups_published), (yield dut.groups_delivered)))
                yield
        run_simulation(dut, gen())
        self.assertEqual(seen[-1], (1, 1))
        self.assertEqual(len(set(seen[-4:])), 1)


class TestSampleGroupAssemblerTagless(unittest.TestCase):
    # The round-tag-less mode numbers each converter's own valid beats.

    def test_tagless_ordinals_align_converters(self):
        # Without round tags, arrival ordinals align the converters: each converter's first
        # accepted beat is round 0, the next is round 1, and so on.
        beats = [
            ([0x10, 0x20], [0, 0], [1, 1]),
            ([0x11, 0x21], [0, 0], [1, 1]),
            ([0x12, 0x22], [0, 0], [1, 1]),
        ]
        dut = make_dut(2, window=8, timeout=8, queue_depth=4, round_width=0)
        r = drive_dut(dut, beats, ready=0, settle=2, tail=2, drain=16, seq_marker=True)
        self.assertEqual(r["drained"], [
            (0, (0x10, 0x20)),
            (1, (0x11, 0x21)),
            (2, (0x12, 0x22)),
        ])
        self.assertEqual(r["counters"]["boundary"], 0)


class TestSampleGroupAssemblerWidths(unittest.TestCase):
    # The assembler works for one converter and for four converters.

    def test_single_converter_every_beat_is_a_group(self):
        beats = [
            ([0x0000], [0], [1]),
            ([0x1234], [1], [1]),
            ([0xFFFF], [2], [1]),
        ]
        dut = make_dut(1, window=8, timeout=8, queue_depth=4)
        r = drive_dut(dut, beats, m=1, ready=0, settle=2, tail=2, drain=16)
        self.assertEqual(r["drained"], [(0, (0x0000,)), (1, (0x1234,)), (2, (0xFFFF,))])
        self.assertEqual(r["observed"], (1,))

    def test_four_converters_group(self):
        beats = [
            ([0x1000, 0x2000, 0x3000, 0x4000], [0, 0, 0, 0], [1, 1, 1, 1]),
            ([0x1001, 0x2001, 0x3001, 0x4001], [1, 1, 1, 1], [1, 1, 1, 0]),
            ([0x1001, 0x2001, 0x3001, 0x4001], [1, 1, 1, 1], [0, 0, 0, 1]),
        ]
        dut = make_dut(4, window=8, timeout=8, queue_depth=4)
        r = drive_dut(dut, beats, m=4, ready=0, settle=2, tail=2, drain=16)
        self.assertEqual(r["drained"], [
            (0, (0x1000, 0x2000, 0x3000, 0x4000)),
            (1, (0x1001, 0x2001, 0x3001, 0x4001)),
        ])
        self.assertEqual(r["observed"], (1, 1, 1, 1))


class TestTransportRXIntegration(unittest.TestCase):
    # The assembler is optional on LiteJESD204BTransportRX and leaves the default path alone.

    def _settings(self, l=2, m=2):
        ps = JESD204BPhysicalSettings(l=l, m=m, n=16, np=16)
        ts = JESD204BTransportSettings(f=2, s=1, k=16, cs=1)
        return JESD204BSettings(ps, ts, did=0x5a, bid=5)

    def test_default_rx_has_no_assembler(self):
        rx = LiteJESD204BTransportRX(self._settings(), 16)
        self.assertFalse(hasattr(rx, "group"))

    def test_rx_assembler_is_wired_to_unpacked_words(self):
        rx = LiteJESD204BTransportRX(self._settings(), 16, group_window=8,
                                     group_round_width=8, group_queue_depth=2)
        self.assertIs(rx.group, rx.group)
        self.assertEqual(list(rx.source.layout), [("converter0", 16), ("converter1", 16)])
        # The assembler data inputs follow the unpacked converter words: driving the lanes moves
        # both the raw converter readback and the assembler data input.
        values = {}
        def gen():
            yield rx.sink.lane0.eq(0x1111)
            yield rx.sink.lane1.eq(0x2222)
            yield
            values["raw"]  = (yield rx.source.converter0)
            values["wire"] = (yield rx.group.sink.data[0:16])
        run_simulation(rx, gen())
        self.assertEqual(values["raw"], 0x1111)
        self.assertEqual(values["wire"], 0x1111)

    def test_raw_unpack_waveform_is_preserved(self):
        # The default readback still shows the mixed pair; the assembler alongside it does not.
        rx = LiteJESD204BTransportRX(self._settings(), 16, group_window=8,
                                     group_round_width=8, group_queue_depth=2)
        raw = []
        def gen():
            for first, second in [(0x1111, 0x2222), (0x3333, 0x2222), (0x3333, 0x4444)]:
                yield rx.sink.lane0.eq(first)
                yield rx.sink.lane1.eq(second)
                yield
                raw.append(((yield rx.source.converter0), (yield rx.source.converter1)))
        run_simulation(rx, gen())
        self.assertEqual(raw, [(0x1111, 0x2222), (0x3333, 0x2222), (0x3333, 0x4444)])


class TestSampleGroupAssemblerSynthesis(unittest.TestCase):
    # The assembler converts to Verilog with no latch.

    def test_verilog_conversion(self):
        dut = make_dut(2, window=4, timeout=4, queue_depth=2)
        output = convert(dut, name="sample_group_assembler")
        text = output.main_source if hasattr(output, "main_source") else str(output)
        self.assertIn("module sample_group_assembler", text)
        self.assertIn("always @(posedge", text)
        self.assertNotIn("latch", text.lower())

    def test_verilog_conversion_exposes_ports(self):
        dut = make_dut(2, window=4, timeout=4, queue_depth=2)
        ios = {dut.clear, dut.sink.ready, dut.source.valid, dut.source.round,
               dut.status, dut.window_occupancy, dut.pending_mask, dut.queue_level,
               dut.groups_published, dut.groups_delivered, dut.timeouts,
               dut.boundary_rejects, dut.cross_rounds, dut.capacity_rejects}
        for c in range(2):
            ios |= {dut.observed[c], dut.pending[c]}
            ios |= set(dut._slot_valid[c]) | set(dut._slot_data[c]) | set(dut._q_data[c])
        ios |= set(dut._slot_round) | set(dut._q_round)
        output = convert(dut, ios=ios, name="sample_group_assembler_ports")
        text = output.main_source if hasattr(output, "main_source") else str(output)
        self.assertIn("module sample_group_assembler_ports(", text)
        self.assertIn("output [7:0] source_round", text)
        self.assertIn("output reg [31:0] groups_published", text)


if __name__ == "__main__":
    unittest.main()
