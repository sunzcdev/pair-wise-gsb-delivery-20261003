"""Cycle-accurate MyHDL simulation tests for ``myhdl.lane_search``.

These tests pin down the ``myhdl-nested-loop-lane-result`` contract directly
in the Python simulator:

* two lanes driven with identical geometry and data return the same per-lane
  value but keep independent result/position/checked/reason/ordinal fields;
* a lane that finishes early or reaches its limit only updates its own
  slots; the other lane's accepted input, result and remaining range survive
  hold windows and independent next-range requests;
* first-legal (``SEARCH_FOUND``), full-range-no-hit (``SEARCH_LIMIT``) and
  zero-length (``SEARCH_EMPTY``) endings are distinguishable per lane;
* the per-lane acceptance ordinal wraps modulo its configured width even on a
  long back-to-back run (the bounded-counter failure mode found by the case
  review is regression-tested here);
* the narrow (2 lanes / small span) and wide (4 lanes / wider span)
  configurations preserve the same per-tick checking behaviour;
* synchronous reset clears every group state.

The generated Verilog/Icarus behaviour is covered in
``myhdl/test/conversion/toVerilog/test_lane_search.py``.
"""

import random

import pytest

from myhdl import Simulation, StopSimulation, delay
from myhdl import (lane_search, lane_search_comb,
                   make_lane_search_signals,
                   make_lane_search_comb_signals,
                   lane_field_widths,
                   SEARCH_IDLE, SEARCH_FOUND, SEARCH_LIMIT, SEARCH_EMPTY)


def _field(packed, lane, width):
    return (int(packed) >> (lane * width)) & ((1 << width) - 1)


def _pack(values, width):
    packed = 0
    for lane, value in enumerate(values):
        packed |= int(value) << (lane * width)
    return packed


def _reference_lane(start, length, legal, max_len):
    """Independent Python model of one lane's bounded first-legal scan."""
    if length <= 0:
        return SEARCH_EMPTY, 0, 0
    checked = 0
    for k in range(max_len):
        if k >= length:
            break
        pos = start + k
        checked += 1
        if (legal >> pos) & 1:
            return SEARCH_FOUND, checked, pos
    return SEARCH_LIMIT, checked, 0


def _snapshot_clocked(s, lanes, pos_w, len_w, reason_w=2, id_w=4):
    return {
        "valid": int(s["result_valid"]),
        "hit": [_field(s["hit_pos"], l, pos_w) for l in range(lanes)],
        "checked": [_field(s["checked"], l, len_w) for l in range(lanes)],
        "cut": [_field(s["cut_pos"], l, pos_w) for l in range(lanes)],
        "reason": [_field(s["reason"], l, reason_w) for l in range(lanes)],
        "seq": [_field(s["seq"], l, id_w) for l in range(lanes)],
    }


def _run_clocked_timeline(steps, lanes=2, space=8, max_len=4, id_width=4,
                          reset_first=True):
    """Run a clocked timeline.

    Each step is ``(req, start_fields, length_fields, legal)`` where the
    field lists are per-lane integers.  A snapshot is taken one delta after
    the rising edge that accepts the step.  Returns the snapshot list.
    """
    pos_w, len_w, reason_w, id_w = lane_field_widths(space, max_len, id_width)
    s = make_lane_search_signals(lanes=lanes, space=space,
                                 max_len=max_len, id_width=id_width)
    dut = lane_search(**s, lanes=lanes, space=space, max_len=max_len,
                      id_width=id_width)
    snapshots = []

    def clkgen():
        while True:
            yield delay(5)
            s["clk"].next = not s["clk"]

    def stimulus():
        if reset_first:
            s["rst"].next = 1
            s["req"].next = 0
            yield s["clk"].posedge
            yield delay(1)
            s["rst"].next = 0
        for req, starts, lengths, legal in steps:
            s["req"].next = req
            s["start"].next = _pack(starts, pos_w)
            s["length"].next = _pack(lengths, len_w)
            s["legal"].next = legal
            yield s["clk"].posedge
            yield delay(1)
            snapshots.append(_snapshot_clocked(
                s, lanes, pos_w, len_w, reason_w, id_w))
            s["req"].next = 0
        raise StopSimulation

    Simulation(dut, clkgen(), stimulus()).run()
    return snapshots


def test_two_identical_lanes_report_independent_fields():
    # Both lanes: start 0, length 2 over an all-legal low span.  The first
    # legal position is 0 for each lane, so both results are equal while the
    # per-lane status slots are distinct registers/fields.
    snaps = _run_clocked_timeline([
        (0b11, [0, 0], [2, 2], 0xFF),
    ])
    snap = snaps[0]
    assert snap["valid"] == 0b11
    assert snap["hit"] == [0, 0]
    assert snap["checked"] == [1, 1]
    assert snap["cut"] == [1, 1]
    assert snap["reason"] == [SEARCH_FOUND, SEARCH_FOUND]
    assert snap["seq"] == [1, 1]
    # The reconstructed searched interval is exactly [start, cut).
    assert all(snap["cut"][l] - snap["checked"][l] == 0 for l in range(2))


def test_hold_and_independent_next_range_per_lane():
    snaps = _run_clocked_timeline([
        # 0: identical symmetric FOUND results.
        (0b11, [0, 0], [2, 2], 0xFF),
        # 1-2: no request; descriptors move to illegal single positions;
        # the settled slots must be held.
        (0b00, [7, 7], [1, 1], 0x00),
        (0b00, [7, 7], [1, 1], 0x00),
        # 3: only lane 0 accepts a range [2, 4) with bits 2,3 illegal ->
        # LIMIT after two checks; lane 1 keeps its FOUND slot.
        (0b01, [2, 0], [2, 2], 0xF0),
        # 4: only lane 1 accepts an empty range -> EMPTY; lane 0 keeps LIMIT.
        (0b10, [0, 0], [0, 0], 0xFF),
        # 5: lane 0 accepts again and finds immediately; lane 1 stays EMPTY.
        (0b01, [0, 0], [2, 2], 0xFF),
    ])
    both, hold1, hold2, lane0_limit, lane1_empty, lane0_found = snaps

    assert hold1 == both
    assert hold2 == both

    assert lane0_limit["valid"] == 0b10  # only lane 1 still qualified FOUND
    assert lane0_limit["reason"] == [SEARCH_LIMIT, SEARCH_FOUND]
    assert lane0_limit["checked"] == [2, 1]
    assert lane0_limit["cut"] == [4, 1]
    assert lane0_limit["hit"] == [0, 0]
    assert lane0_limit["seq"] == [2, 1]  # lane0 accepted twice, lane1 once

    assert lane1_empty["valid"] == 0b00
    assert lane1_empty["reason"] == [SEARCH_LIMIT, SEARCH_EMPTY]
    assert lane1_empty["checked"] == [2, 0]
    assert lane1_empty["cut"] == [4, 0]
    assert lane1_empty["seq"] == [2, 2]

    assert lane0_found["valid"] == 0b01
    assert lane0_found["reason"] == [SEARCH_FOUND, SEARCH_EMPTY]
    assert lane0_found["checked"] == [1, 0]
    assert lane0_found["cut"] == [1, 0]
    assert lane0_found["seq"] == [3, 2]


def test_empty_and_full_ranges_have_distinct_reasons():
    snaps = _run_clocked_timeline([
        # lane0 empty; lane1 full [0,4) with no legal bit -> LIMIT checked 4.
        (0b11, [0, 0], [0, 4], 0x00),
        # lane0 accepts [4,8) where only position 7 is legal -> FOUND at 7;
        # lane1 is not requested and keeps its step-1 LIMIT slot.
        (0b01, [4, 0], [4, 0], 0x80),
    ])
    first, second = snaps
    assert first["reason"] == [SEARCH_EMPTY, SEARCH_LIMIT]
    assert first["checked"] == [0, 4]
    assert first["cut"] == [0, 4]
    assert first["valid"] == 0b00
    assert second["reason"] == [SEARCH_FOUND, SEARCH_LIMIT]
    assert second["hit"][0] == 7
    assert second["checked"][0] == 4
    assert second["cut"][0] == 8
    assert (second["valid"] & 0b01) == 1
    assert second["reason"][1] == SEARCH_LIMIT
    assert second["checked"][1] == 4


def test_seq_wraps_at_configured_width_without_error():
    # id_width=2: the per-lane ordinal wraps modulo 4.  Drive lane 0 for
    # ten accepted ranges and lane 1 for three; no bounds exception may
    # escape the Python simulator.
    snaps = _run_clocked_timeline([
        (0b01, [0, 0], [1, 1], 0x01) for _ in range(10)
    ] + [
        (0b10, [0, 0], [1, 1], 0x01) for _ in range(3)
    ], lanes=2, space=8, max_len=4, id_width=2)
    last = snaps[-1]
    assert last["seq"][0] == 10 % 4 == 2
    assert last["seq"][1] == 3 % 4 == 3


def test_default_width_seq_survives_more_than_256_accepts():
    # Regression for the bounded-counter failure observed in the sibling
    # case review: a default 8-bit ordinal must keep accepting past 256.
    steps = [(0b01, [0, 0], [1, 1], 0x01) for _ in range(260)]
    snaps = _run_clocked_timeline(steps, id_width=8)
    assert snaps[-1]["seq"][0] == 260 % 256 == 4
    assert len(snaps) == 260


def test_synchronous_reset_clears_group_state():
    snaps = _run_clocked_timeline([
        (0b11, [0, 0], [2, 2], 0xFF),
    ])
    assert snaps[0]["valid"] == 0b11
    # A separate run whose first clock is reset then a request is covered by
    # reset_first; here explicitly pulse reset after the request.
    pos_w, len_w, _, id_w = lane_field_widths(2, 4, 4)
    s = make_lane_search_signals(lanes=2, space=8, max_len=4, id_width=4)
    dut = lane_search(**s)
    after_reset = []

    def clkgen():
        while True:
            yield delay(5)
            s["clk"].next = not s["clk"]

    def stimulus():
        s["rst"].next = 0
        s["req"].next = 0b11
        s["start"].next = _pack([0, 0], pos_w)
        s["length"].next = _pack([2, 2], len_w)
        s["legal"].next = 0xFF
        yield s["clk"].posedge
        yield delay(1)
        s["req"].next = 0
        s["rst"].next = 1
        yield s["clk"].posedge
        yield delay(1)
        after_reset.append(_snapshot_clocked(s, 2, pos_w, len_w, id_w=id_w))
        raise StopSimulation

    Simulation(dut, clkgen(), stimulus()).run()
    snap = after_reset[0]
    assert snap["valid"] == 0
    assert snap["hit"] == [0, 0]
    assert snap["checked"] == [0, 0]
    assert snap["cut"] == [0, 0]
    assert snap["reason"] == [SEARCH_IDLE, SEARCH_IDLE]
    assert snap["seq"] == [0, 0]


@pytest.mark.parametrize("lanes,space,max_len", [
    (2, 4, 2),    # narrow specification
    (2, 8, 4),    # evidence-like specification
    (4, 16, 8),   # wider specification
])
def test_clocked_configurations_keep_full_checking(lanes, space, max_len):
    rng = random.Random(76891 + lanes * 100 + space)
    pos_w, len_w, _, id_w = lane_field_widths(space, max_len, 4)
    steps = []
    expected = []
    for _ in range(24):
        req = rng.randrange(1 << lanes)
        starts = [rng.randrange(0, space - max_len + 1) for _ in range(lanes)]
        lengths = [rng.randrange(0, max_len + 1) for _ in range(lanes)]
        legal = rng.randrange(1 << space)
        steps.append((req, starts, lengths, legal))
        lane_exp = []
        for l in range(lanes):
            if (req >> l) & 1:
                lane_exp.append(_reference_lane(starts[l], lengths[l],
                                               legal, max_len))
            else:
                lane_exp.append(None)
        expected.append(lane_exp)

    snaps = _run_clocked_timeline(steps, lanes=lanes, space=space,
                                  max_len=max_len, id_width=4)
    for step_index, (snap, exp_lanes) in enumerate(zip(snaps, expected)):
        for l, exp in enumerate(exp_lanes):
            if exp is None:
                # Unrequested lanes retain their previous slot; the timeline
                # helper deasserts req after each step, so only compare the
                # lane that was requested in this step below.
                continue
            reason, checked, hit = exp
            assert snap["reason"][l] == reason, (step_index, l, snap, exp)
            assert snap["checked"][l] == checked
            assert snap["hit"][l] == hit
            assert snap["cut"][l] == (
                (steps[step_index][1][l] + checked) if reason != SEARCH_EMPTY
                else steps[step_index][1][l])
            assert ((snap["valid"] >> l) & 1) == (reason == SEARCH_FOUND)


def test_comb_core_matches_reference_on_many_vectors():
    lanes, space, max_len = 2, 8, 4
    pos_w, len_w, reason_w, _ = lane_field_widths(space, max_len)
    s = make_lane_search_comb_signals(lanes=lanes, space=space,
                                      max_len=max_len)
    dut = lane_search_comb(**s, lanes=lanes, space=space, max_len=max_len)
    rng = random.Random(768910)
    vectors = []
    for _ in range(120):
        le = rng.randrange(1 << lanes)
        starts = [rng.randrange(0, space - max_len + 1) for _ in range(lanes)]
        lengths = [rng.randrange(0, max_len + 1) for _ in range(lanes)]
        legal = rng.randrange(1 << space)
        vectors.append((le, starts, lengths, legal))
    snapshots = []

    def stimulus():
        for le, starts, lengths, legal in vectors:
            s["lane_en"].next = le
            s["start"].next = _pack(starts, pos_w)
            s["length"].next = _pack(lengths, len_w)
            s["legal"].next = legal
            yield delay(1)
            snapshots.append({
                "found": int(s["found"]),
                "hit": [_field(s["hit_pos"], l, pos_w) for l in range(lanes)],
                "checked": [_field(s["checked"], l, len_w) for l in range(lanes)],
                "cut": [_field(s["cut_pos"], l, pos_w) for l in range(lanes)],
                "reason": [_field(s["reason"], l, reason_w) for l in range(lanes)],
            })
        raise StopSimulation

    Simulation(dut, stimulus()).run()
    assert len(snapshots) == len(vectors)
    for i, ((le, starts, lengths, legal), snap) in enumerate(zip(vectors, snapshots)):
        for l in range(lanes):
            if (le >> l) & 1:
                reason, checked, hit = _reference_lane(
                    starts[l], lengths[l], legal, max_len)
                assert snap["reason"][l] == reason, (i, l, snap)
                assert snap["checked"][l] == checked
                assert snap["hit"][l] == hit
                assert snap["cut"][l] == starts[l] + checked
                assert ((snap["found"] >> l) & 1) == (reason == SEARCH_FOUND)
            else:
                assert snap["reason"][l] == SEARCH_IDLE
                assert snap["checked"][l] == 0
                assert snap["hit"][l] == 0
                assert snap["cut"][l] == 0
                assert ((snap["found"] >> l) & 1) == 0


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
